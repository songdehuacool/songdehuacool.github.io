---
title: "Redis 分布式锁的边界：从 SET NX 到 Fencing，10 组 Go 时序验证"
date: 2026-12-11T19:30:00+08:00
lastmod: 2026-12-11T19:30:00+08:00
draft: false
author: "songdehua"
description: "从订单状态竞争出发，拆解 Redis 锁的 TTL、Lua、安全释放、看门狗、可重入、Redlock 与 Fencing，并用 10 个 Go 并发模型实验验证失效边界。"
summary: "锁记录还在，不意味着业务永远安全；锁记录消失，也不会让旧进程停下来。用 Go 时序实验讲清 Redis 分布式锁的保证与边界。"
slug: "redis-lease-fencing"
url: "/posts/redis-lease-fencing/"
categories: ["分布式系统"]
tags: ["Redis", "Go", "分布式锁", "Fencing Token", "一致性"]
images: ["/images/articles/redis-lock/lease-failure.svg"]
---

# Redis 分布式锁的边界：从 SET NX 到 Fencing，10 组 Go 时序验证

> **核心结论**：Redis 锁是一种有期限的协调机制，而不是业务正确性的最后防线。即使使用 owner 比较解锁和自动续期，旧进程也可能在租约过期后继续执行。状态迁移、幂等、代次约束必须在业务数据的原子提交路径里成立。

想象一个订单：支付回调、超时关闭任务和人工补偿几乎同时到达。三个 Go 服务实例可能分别进入代码中的 `sync.Mutex`，因为各个进程并不共享互斥量。把锁放进 Redis 以后，我们解决了实例之间的竞争，但新的问题是：**收到加锁成功，就能保证后续业务写入一定安全吗？**

本文不仅给出常见实现，也沿着每一个失败窗口往下推导：超时与重试、误删新锁、租约过期、看门狗停止、可重入语义、复制提升、多数派假设，以及 **fencing token 为什么必须被资源端实际检查**。我另外写了一个 Go 逻辑时钟模型，把其中 10 种时序变成不依赖睡眠的测试。

**阅读路线**：先理解锁提供什么，再看锁失效后的业务写入，最后对照可运行代码和选型清单。若只需要处理可容忍重复执行的任务，可以从加锁与释放开始；若涉及不可逆状态变更，请重点关注后半段的数据约束。

## 从资源竞争确定锁的作用范围

设有三个服务实例，同时处理订单 `1001`。如果每个实例各有一个 `sync.Mutex`，它们都可能成功进入各自的临界区，因为三个互斥锁的状态位于三个独立进程。

分布式锁将竞争状态放到所有参与者都能访问的服务中。订单锁可以使用 `lock:order:1001`，不同实例针对同一订单竞争同一个键。键中应包含必要的业务命名空间，在多租户系统中还要加入租户或工作区，避免无关资源相互阻塞。

资源粒度决定并行度。所有订单共用一把锁，会把独立订单串行化。每个订单一把锁，则允许订单之间并行。支付涉及订单与账户两个资源时，还需要确定加锁顺序，避免两个任务以相反顺序各占一把锁。

这里同时存在两类状态。Redis 保存谁在租期内持有锁，业务存储保存订单能否从当前状态迁移到目标状态。订单状态迁移仍应有自己的约束，例如只允许待支付订单关闭。后面讨论的网络延迟和租约失效，会说明这两层怎样配合。

## SETNX 提供最初的竞争入口

Redis 的 `SETNX key value` 只在键不存在时写入。两个客户端竞争同一个不存在的键时，一个先完成写入，另一个会看到键已存在。

```text
SETNX lock:order:1001 attempt-A
```

返回 `1` 表示写入成功，返回 `0` 表示条件不满足。这个入口足以表达“只有一个申请者创建锁记录”。但如果成功的进程退出，且没有执行删除，其他申请者就会一直遇到已存在的键。

给锁设置 TTL 可以让它在客户端失联后释放。下面这种拆分方式存在中断窗口。

```text
SETNX lock:order:1001 attempt-A
PEXPIRE lock:order:1001 30000
```

即使客户端只在 `SETNX` 返回 `1` 时设置 TTL，进程在两个命令之间退出仍会留下没有 TTL 的锁。若不检查返回值，还可能修改其他持有者的租期。加锁条件和过期时间应在一次命令里完成。

```text
SET lock:order:1001 attempt-A NX PX 30000
```

`NX` 要求键不存在，`PX` 指定毫秒级 TTL。调用方依据命令结果判断是否取得锁。网络超时还需要表达“结果未知”，因为服务端可能已执行成功而响应丢失。客户端可以在可控的剩余时间内核对自己的标识和租约状态，也可以停止本次尝试并等待该租约结束，随后发起新尝试。[SET 命令定义](https://redis.io/docs/latest/commands/set/)

### 持有者标识应绑定一次持锁周期

固定机器名、进程 ID、线程 ID 都可能在其他时间复用。更稳妥的做法是为每次新的持锁周期生成随机标识，再把它保存在锁的 value 中。

```go
func newOwnerToken() (string, error) {
    var raw [16]byte
    if _, err := rand.Read(raw[:]); err != nil {
        return "", err
    }
    return hex.EncodeToString(raw[:]), nil
}
```

同一次请求重试需要结合客户端协议处理，新的持锁周期使用新的标识。可重入调用则在当前持锁周期内共享 owner。这样，旧的解锁回调就能与新持有者区分开。

## 安全解锁需要比较 owner 并原子删除

直接删除锁记录会出现以下时序。

![A 租约过期、B 成为新持有者后，A 恢复执行引发误删与陈旧写入的时间线](/images/articles/redis-lock/lease-failure.svg)

*图 1：A 的本地执行不会随 Redis TTL 到期自动中止。图中所有时间均为教学场景。*

客户端 A 恢复后，只知道自己曾经获得过锁。当前记录可能已经属于 B，所以释放时必须比较 owner。

在客户端分别执行 `GET` 和 `DEL` 仍有间隙。A 读到自己的 owner 后暂停，锁到期、B 加锁，随后 A 再删除，仍会误删 B。比较和删除需要在 Redis 服务端连续执行。

```lua
-- KEYS[1] 为锁键，ARGV[1] 为本次持锁的 owner。
local currentOwner = redis.call('GET', KEYS[1])
if currentOwner ~= ARGV[1] then
    return 0
end
return redis.call('DEL', KEYS[1])
```

这段脚本依靠 Redis 执行脚本期间对其他客户端操作的隔离，消除了比较与删除之间被另一条操作插入的窗口。脚本返回 `0` 时，可能是租约已过期，也可能是已有新持有者，调用方应将本次释放视为没有删除到自己的锁。[Redis Lua 执行说明](https://redis.io/docs/latest/develop/programmability/eval-intro/)

Redis 8.4 起还提供 `DELEX key IFEQ value`，可以直接按字符串值比较后删除。例如 `DELEX lock:order:1001 IFEQ attempt-A`。较旧版本可继续使用上面的 Lua。采用新命令前应核对服务端与客户端支持情况，这个命令也不能替代后文 Hash 重入锁的递减逻辑。[DELEX 命令定义](https://redis.io/docs/latest/commands/delex/)

### 原子执行还有错误处理边界

脚本中前面的写入一旦已经发生，后续命令报错不会自动撤销这些修改。因此，应先验证输入、键类型和分支条件，再执行必要写入，保持脚本短小，并明确调用方怎样处理返回值和执行错误。`redis.call` 的错误传播与 `redis.pcall` 的错误返回也需要区分。[Redis Lua API](https://redis.io/docs/latest/develop/programmability/lua-api/)

Lua 脚本也无法把 Redis 的删除和另一台数据库的业务提交合并成一个事务。脚本保护的原子范围仍在 Redis 内。

`SET NX PX` 已经在同一条命令中完成条件写入与设置租期，无需再包一层 Lua。比较 owner 后删除、比较 owner 后续期则涉及条件组合，需要使用服务端原子命令或脚本完成。

## TTL 把永久持锁变成有期限的租约

TTL 解决了持有者停止释放后的等待问题，同时引入了一个条件。业务执行可能比租约更久。

| 时刻 | 客户端 A | Redis | 客户端 B |
|---|---|---|---|
| t0 | 获得 30 秒租约 | owner-A | 等待 |
| t1 | 调用下游后长时间停顿 | owner-A | 等待 |
| t30 | 仍停顿 | 租约到期 | 加锁成功 |
| t35 | 恢复执行旧任务 | owner-B | 正在处理新任务 |

到了 t35，Redis 里只有 B 的锁，但 A 的业务代码仍能运行。过期操作只改变 Redis 中的记录，无法停止另一个进程里的指令。

固定 TTL 的选择需要同时考虑业务执行时间、网络往返、排队和暂停余量。TTL 较短，失联任务的锁释放较快，也更容易在正常长任务中到期。TTL 较长，任务故障后其他客户端等待更久。业务耗时分布与下游超时应进入配置依据。

对于远端状态修改，还需要回答一个更具体的问题。如果旧任务在失去租约后恢复，目标存储能否识别并拒绝这次写入。下文的 fencing token 部分会处理这个问题。

## 看门狗持续续期，也需要可结束的生命周期

看门狗会在持锁期间周期性延长 TTL。以 30 秒租约、约 10 秒检查一次为例，只要任务仍在有效运行、客户端能及时完成续期，租约就能覆盖较长的业务时间。具体周期和调度策略属于客户端实现，需要核对版本。

续期操作同样要比较 owner。直接执行 `PEXPIRE` 会在旧任务恢复时给新持有者续期，使任务与锁状态发生错配。

```lua
-- ARGV[2] 需由调用方保证为合法的正整数毫秒值。
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
    return 0
end
return redis.call('PEXPIRE', KEYS[1], ARGV[2])
```

续期失败应有明确的处理路径。收到 owner 不匹配，说明当前持有权已丢失。收到网络错误，说明无法确认续期结果。客户端应更新租约状态、通知业务取消，并结合剩余有效期和下游约束决定能否继续提交。

### 守护线程无法替代任务生命周期管理

Java 的 daemon 属性影响 JVM 何时退出。它没有建立某个守护线程与某个业务线程一一绑定的生命周期。一个业务线程结束后，只要 JVM 继续运行，续期任务仍可能存在。需要由正常释放、取消和异常清理显式注销续期任务。[Java Thread 文档](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Thread.html)

Go 中的 goroutine 也需要由代码安排退出。一个持锁封装通常要管理以下对象。

| 对象 | 责任 |
|---|---|
| owner token | 标识当前持锁周期 |
| 业务 context | 将上游取消与租约失效传递给业务 |
| 续期任务的取消函数 | 业务结束时停止续期 |
| 续期任务退出信号 | 确认后台任务已经退出 |
| 独立且短时限的清理 context | 上游 context 已取消时，仍可尝试安全释放自己的锁 |

清理时应协调续期任务结束，再执行按 owner 解锁。即使迟到续期请求最终到达服务端，也必须依赖 owner 校验防止影响下一个持有者。业务函数要主动观察 context，已经发送的下游请求还需要下游自身的幂等或写入约束。

### 固定租期与自动续期的调用差别

Redisson 的普通锁支持自动续期，并提供 `leaseTime` 参数。核对固定源码版本可以看到，显式传入正 leaseTime 时走固定租期分支，未指定固定租期的调用才在相应分支注册续期。使用时应根据具体方法签名理解行为。[Redisson 锁说明](https://redisson.pro/docs/data-and-services/locks-and-synchronizers/)

在本文核对的 `RedissonLock` 源码中，`tryAcquireOnceAsync`、`tryAcquireAsync` 和 `scheduleExpirationRenewal` 构成这条路径。固定版本便于读者重复定位，后续版本可能变化。[源码版本 4cc1de24](https://github.com/redisson/redisson/blob/4cc1de24a5c1a4c7a74618b0dfe72120ecbc3ee0/redisson/src/main/java/org/redisson/RedissonLock.java)

即使有续期，客户端整体暂停、网络隔离、服务端异常或业务永久阻塞仍要处理。任务本身应有截止时间，避免客户端存活时无期限地维持一个已经失去业务进展的锁。

## 可重入要表达持有者、计数与完整释放

一个任务进入支付处理方法，内部又调用订单准备方法。如果两个方法都会获取同一把不可重入锁，第二次获取就可能等待第一次释放，而第一次释放又要等内部方法返回。

可重入锁允许同一持有者再次进入，并记录持有层数。第一次进入记为 1，第二次进入记为 2，退出一层减为 1，最后一层退出时才真正释放。

下面用简化 Java 代码展示嵌套关系。实际业务中的锁对象必须按资源确定，同一个订单获取同一对象。

```java
void markPaid(String orderId, Lock orderLock) {
    orderLock.lock();
    try {
        updateStatusWithExpectedState(orderId, "PENDING", "PAID");
        prepareOrder(orderId, orderLock);
    } finally {
        orderLock.unlock();
    }
}

void prepareOrder(String orderId, Lock orderLock) {
    orderLock.lock();
    try {
        updateStatusWithExpectedState(orderId, "PAID", "PREPARING");
    } finally {
        orderLock.unlock();
    }
}
```

示例中的 `Lock` 需要具备可重入语义。如果传入 `ReentrantLock`，互斥范围只在本 JVM 中。如果传入适配的分布式锁，实现才会协调其他实例。涉及真实仓储通知时，还需处理远端副作用和请求超时。

### 用 Hash 表达分布式重入计数

可以将锁 key 对应到一个 Hash，其中 field 是 owner，value 是当前重入次数。整个 Hash 同时只能属于一个 owner。

下面这个两步例子说明了容易遗漏的条件。

```text
HSETNX lock:order:1001 owner-A 1
HSETNX lock:order:1001 owner-B 1
```

两个字段原本都不存在，所以两条命令可以分别成功。`HSETNX` 只约束字段是否存在。构建互斥锁还需要检查整个 key 是否已被其他 owner 占有。[HSETNX 定义](https://redis.io/docs/latest/commands/hsetnx/)

下面的教学脚本完整表达该条件。它使用独立的 Hash 锁命名空间，调用方需确保 TTL 为正。

```lua
-- KEYS[1] 为 Hash 锁键，ARGV[1] 为 owner，ARGV[2] 为 TTL。
if redis.call('EXISTS', KEYS[1]) == 0 then
    redis.call('HSET', KEYS[1], ARGV[1], 1)
    redis.call('PEXPIRE', KEYS[1], ARGV[2])
    return 1
end

if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 0 then
    return 0
end

redis.call('HINCRBY', KEYS[1], ARGV[1], 1)
redis.call('PEXPIRE', KEYS[1], ARGV[2])
return 1
```

释放脚本同样要核对 owner，并对计数做对称处理。

```lua
if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 0 then
    return -1
end

local remaining = redis.call('HINCRBY', KEYS[1], ARGV[1], -1)
if remaining > 0 then
    redis.call('PEXPIRE', KEYS[1], ARGV[2])
    return 0
end

redis.call('DEL', KEYS[1])
return 1
```

返回 `-1` 表示 owner 不匹配，`0` 表示还有重入层，`1` 表示完整释放。调用方应区分这些情况，避免把部分退出当作可交接给下一个任务的时机。

这里还有一个重试问题。重入计数的增减本身有副作用，如果脚本已经执行、响应丢失，盲目重试就可能多加或多减一次。上面的脚本只用于解释状态条件，生产客户端还要设计重试身份或限制非幂等操作重试。固定版本 Redisson 的 `unlockInnerAsync` 中可以看到请求标识与解锁结果记录的处理，读源码时应连同这部分一起看。[源码定位](https://github.com/redisson/redisson/blob/4cc1de24a5c1a4c7a74618b0dfe72120ecbc3ee0/redisson/src/main/java/org/redisson/RedissonLock.java)

还需要区分首次申请和已有租约的重入。上面的脚本允许键不存在时创建新记录，不能替客户端识别已经失效的业务上下文。已有租约的重入可以使用仅接受当前 owner、缺失时返回丢失的专用入口，避免旧上下文重新创建租约。重新申请需要终止旧业务路径，开始新的持锁周期并生成新 owner。

### 本地计数器方案保留了哪些复杂度

另一种实现让 Redis String 只保存 owner，重入次数保存在客户端。它适合所有重入调用共享同一个进程内的持锁上下文，且库能管理好并发、租约和对象生命周期的场景。

| 维度 | Redis Hash 计数 | 本地计数配合 Redis owner |
|---|---|---|
| 计数位置 | 服务端集中保存 | 当前客户端保存 |
| 重入操作 | 需要服务端判断与递增 | 本地判断，但仍依赖当前租约有效性 |
| 本地进程重启 | 原 owner 与租约仍要重新确认 | 本地计数会丢失 |
| 释放处理 | 服务端递减，最后一层删除 | 本地最后一层退出时请求安全删除 |
| 额外关注 | 递增递减的结果未知与重试 | 本地并发同步、owner 隔离、过期后旧计数 |

本地表若只按锁名称记录次数，两个并发任务可能错误共享重入权。至少要绑定当前 owner 和持锁代次。已经过期的上下文应失效，不能只凭本地计数继续进入。

Go 的普通 `sync.Mutex` 没有可重入接口，标准库也没有用于应用锁归属的 goroutine ID 接口。设计 Go 服务时，可以显式向顺序的嵌套调用传递持锁上下文，或者由外层统一加锁，内部函数在已经持锁的约定下运行。共享 owner 的并发子任务仍需单独处理本地同步。

## 等待机制决定竞争成本和响应体验

竞争失败后可以立即返回，也可以等待到截止时间。前者适合调用方愿意稍后重试的任务，后者适合短时间竞争且希望一次调用内完成的操作。业务应明确等待预算，避免把无限等待传递给上游。

### 轮询要有退避、抖动和取消

完全无间隔地反复请求会造成忙等。循环中等待 100 毫秒再请求属于定时轮询，主要代价还包括 Redis 命令量、网络往返和唤醒开销。

一个合适的等待循环需要记录总截止时间，给单次 Redis 请求设置超时，并在失败后退避。增加随机抖动可以避免大量客户端按同一节奏一起冲击锁服务。

Go 中等待定时器时同时监听 `ctx.Done()`，这样用户取消或上游截止后能够及时退出等待。无论使用轮询还是通知，真正进入业务前都要根据成功加锁的响应和剩余有效期作判断。

下面展示等待循环的接口示意。调用方传入有总截止时间的 `ctx`，`tryOnce` 负责单次加锁、记录 owner 与有效期，并将通信结果未知作为错误返回。示例用 `jitter` 作为 `math/rand/v2` 的导入别名，随机数仅用于等待抖动。

```go
func waitAcquire(ctx context.Context,
    tryOnce func(context.Context) (bool, error),
) error {
    delay := 5 * time.Millisecond
    const maxDelay = 100 * time.Millisecond
    for {
        if err := ctx.Err(); err != nil {
            return err
        }
        attemptCtx, cancel := context.WithTimeout(ctx, 100*time.Millisecond)
        acquired, err := tryOnce(attemptCtx)
        cancel()
        if err != nil {
            // 结果未知交给上层核对，不能直接当成竞争失败重试。
            return err
        }
        if acquired {
            return nil
        }

        pause := delay/2 + time.Duration(jitter.Int64N(int64(delay/2)+1))
        timer := time.NewTimer(pause)
        select {
        case <-ctx.Done():
            timer.Stop()
            return ctx.Err()
        case <-timer.C:
        }
        delay *= 2
        if delay > maxDelay {
            delay = maxDelay
        }
    }
}
```

其中 5 毫秒、100 毫秒只是演示参数，实际应根据竞争量与延迟预算调整。上层还要接管已获取租约的释放、续期和取消，处理请求刚成功便被取消的时序。此片段不包含完整 Redis 客户端协议。

### Pub/Sub 唤醒之后仍要重新竞争

释放锁时发送通知，等待者收到后再次尝试，可以减少持续轮询。但通知只是“现在可能有机会”，同一通知可能唤醒多个等待者，最终仍以加锁命令的结果为准。

一个完整流程通常是首次尝试失败后订阅通知，确认订阅建立，再尝试一次。这样可以处理首次失败与订阅生效之间发生的释放。随后等待通知、超时或取消，在唤醒后重新竞争。

订阅端掉线会丢失消息，而且依赖释放脚本的通知无法自然覆盖持有者直接崩溃后由 TTL 释放的所有时序。等待端因此需要超时回查。Redis Pub/Sub 提供至多一次投递语义，客户端必须容忍丢通知。[Pub/Sub 文档](https://redis.io/docs/latest/develop/pubsub/)

普通通知竞争也无法自然保证公平。如果某个请求的网络更快，它可能连续抢先。业务确实需要先来先服务时，需要排队协议和队列条目的清理策略，并评估额外成本。

## 主从切换会改变锁状态的可信基础

普通异步复制下存在这样一条路径。A 在主节点写入锁并收到成功响应，复制尚未到达从节点时主节点故障。从节点被提升后，锁键不存在，B 可以成功加锁。两个客户端都曾收到成功响应。

锁键在单个主节点上的条件写入保证，不能直接覆盖复制故障后的新主节点。评估客户端时，应检查它是否等待副本同步、等待多少副本、等待超时如何返回，以及实际故障提升会选择哪个副本。

Redis 的 `WAIT` 可以等待此前写入被一定数量的副本确认，提升实际数据安全性。其官方文档也明确限定了它与强一致存储的差别，仍需结合复制、故障提升和持久化条件判断保证。[WAIT 文档](https://redis.io/docs/latest/commands/wait/)

Redisson 当前文档提供副本同步检查的配置说明。落地时要同时核对使用版本、拓扑和配置，避免只根据“使用了 Redisson”推导出所有故障下的互斥性。[Redisson 可靠性说明](https://redisson.pro/docs/data-and-services/locks-and-synchronizers/)

需要观察的故障还包括锁服务重启、数据回滚和分区。单个节点上 TTL 正常，并不能解释这些跨节点、跨时间的情况。

## Redlock 的多数派要结合有效期计算

Redlock 将一次获取分散到多个相互独立的 Redis 主节点。以 5 个节点为例，需要取得至少 3 个节点的锁，并计算整个获取过程消耗的时间。

完整步骤包含以下内容。

1. 记录获取开始时间，使用同一 owner 和 TTL 向多个节点申请。
2. 对单节点请求设置较短超时，避免一个故障节点耗尽整个租期。
3. 统计成功节点数，要求达到多数派。
4. 从 TTL 中扣除获取总耗时和时钟漂移余量，要求剩余有效期为正。
5. 条件不满足时，向所有节点尝试按 owner 释放本轮锁，覆盖已知成功与响应未知的节点。
6. 条件满足时，在剩余有效期内完成受保护工作，或者执行满足该协议的续期。

业务正常完成后，同样向全部节点尝试按 owner 释放本轮锁，覆盖已知成功与响应未知的节点。

公式可以写成 `有效期 = TTL − 获取耗时 − 漂移余量`。例如 TTL 为 10 秒，获取花费 9.9 秒，预留余量为 0.2 秒，即使收到了 3 份成功响应，也已经没有可用的租期。多数派与剩余时间需要同时成立。[Redis Redlock 说明](https://redis.io/docs/latest/develop/clients/patterns/distributed-locks/)

两个多数集合会相交，但安全推理还依赖相交节点在相应时间段保留有效锁状态。节点丢失数据后立即重新加入、客户端长暂停或时钟异常，都会影响推理条件。部署数量和多数票本身无法省略这些条件。

Redlock 增加了节点、往返和故障恢复的复杂度。它的适用性应依据故障模型、延迟预算和业务对重复执行的容忍度判断。Redis 官方说明和分布式系统研究中的批评使用了需要仔细区分的假设，评审时应把它们写进选型依据。

截至本文整理时，Redisson 参考文档将其 `RedLock` 对象标为弃用，建议根据需求考虑带副本同步检查的 `RLock` 或带 fencing 的 `RFencedLock`。这是客户端的维护与选型现状，读者应结合项目实际使用的版本核对。后两种机制也各有前提，仍需检查副本故障恢复和资源端令牌校验。[Redisson RedLock 状态](https://redisson.pro/docs/data-and-services/locks-and-synchronizers/#redlock)

ZooKeeper 一类协调服务也能通过临时节点、顺序和监听构建锁。选择它时仍要处理会话过期后客户端继续运行的情况，并测量具体拓扑、竞争量和负载下的延迟。性能结论需要相同条件的实验。

## 用 fencing token 拦住已经过期的写入者

owner token 可以证明当前 Redis 记录是否属于某次持锁周期。它是随机标识，缺少先后顺序。对于数据库来说，收到一个随机 UUID 无法判断这次写入是否来自更旧的持有者。

fencing token 为每次新的授权赋予递增代次。目标存储记住已经接受的最大代次，在更新数据的同一原子操作中拒绝更旧代次。

| 时序 | 请求 | 目标存储的行为 |
|---|---|---|
| A 获得授权 | token=41 | A 随后暂停 |
| A 租约到期，B 获得授权 | token=42 | B 写入，存储把最大已接受代次推进到 42 |
| A 恢复后提交 | token=41 | 41 小于 42，拒绝旧写入 |

代次必须进入受保护资源的校验路径。只把 token 写进日志没有约束效果。用于生成 token 的机制还要确保授权与代次对应、故障后不回退。先在一处获取锁、再从另一处随意取一个序号，会在两步之间产生暂停与错配风险。[fencing 的问题背景](https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html)

### 单次提交可以怎样表达

下面的 SQL 描述“一次授权最多进行一次目标更新”的模型，token 来自已经建立好顺序保证的授权机制。

```sql
UPDATE protected_resource
SET payload = :payload,
    last_fence = :fence
WHERE resource_id = :resource_id
  AND last_fence < :fence;
```

检查受影响行数，确认更新是否被接受。数据库需要让条件检查和数据修改构成一个原子更新。资源初始化时应有明确的初始代次。

这个模型还有两个需要讲清楚的条件。

第一，同一 token 下如果允许多次合法写入，就需要在接受较大代次后，对相同代次使用额外的操作序号或幂等键。上面的严格小于条件适用于每次授权只有一次提交。

第二，目标存储只有在见过较新代次后，才能据此拒绝较旧代次。如果 A 的租约刚到期，而 B 的较新代次还没有到达该存储，单靠最大已见代次无法感知远处的 TTL。需要更严格的授权生效时点时，应在资源侧登记新授权，或者把授权与更新纳入可协调的事务协议。

订单还可以增加 `status = 'PENDING'`、版本号等业务条件。fencing、业务状态机和请求幂等分别约束不同问题，组合时要明确每个字段的职责。

## Go 客户端封装需要暴露哪些状态

为了让业务正确使用锁，接口至少要能表达竞争失败、通信结果未知、租约丢失和正常完成。只返回一个 `bool` 容易把这些情况混在一起。

可以围绕一次持锁周期维护以下状态。

```mermaid
stateDiagram-v2
    [*] --> Acquiring
    Acquiring --> Held: 成功且有效期足够
    Acquiring --> Uncertain: 响应超时
    Acquiring --> Finished: 竞争失败或取消
    Held --> Lost: 续期失败或租约到期
    Held --> Releasing: 业务结束
    Lost --> Releasing: 停止业务并清理
    Releasing --> Finished: 清理完成或交由 TTL
    Uncertain --> Finished: 核对或等待到期
```

状态转移与业务提交之间仍然可能发生暂停。即使在写入前检查了一次 `Held`，线程也可能在检查后、写入前停顿。因此，客户端状态检查与下游原子约束需要同时设计。

面向 Go 业务代码，建议检查以下具体行为。

- 获取、等待、续期和释放分别有超时，整个业务有自己的截止时间。
- 续期返回 owner 不匹配时，取消当前任务并记录锁已丢失。
- 业务 context 已取消后，清理使用独立的短时限 context。
- 等待与续期 goroutine 有明确的退出通道，业务完成后能等待它们结束。
- 解锁失败会留下可观察结果，TTL 作为后续释放机制。
- 写业务数据时执行状态、版本或 fencing 检查，并处理检查未通过的分支。

这些条目决定锁库的错误能否传到业务层。HTTP 请求超时、Redis 客户端自动重试、后台 goroutine 生命周期和数据库事务需要在同一个调用链里检查。

## 可复现实验覆盖协议时序

本文配套的 Go 实验用逻辑时钟表示租期，显式安排 A 暂停、租约过期、B 获取、A 恢复的顺序。这样每次执行都能稳定到达同一个失败窗口。

模型中的锁服务由互斥锁串行化状态变更，模拟单个仲裁点的命令交错。代码将锁状态与业务资源分开，便于观察“锁记录正确、旧业务写入仍然发生”的情况。

实验围绕以下断言组织。

| 场景 | 要观察的结果 |
|---|---|
| A 过期、B 获取后执行无条件删除 | B 的锁会被旧任务删除 |
| A 检查 owner 后暂停，B 获取后 A 再删除 | 分离的检查与删除仍会误删 B |
| 同一时序下按 owner 删除 | B 的锁保留 |
| 旧 owner 尝试续期 | 续期失败，不影响 B 的租约 |
| A 过期后继续修改无约束业务资源 | 旧写入仍然可以成功 |
| B 的较新代次已被资源接受，A 再写 | A 的旧代次被拒绝 |
| B 已获新租约但尚未把新代次交给资源 | 资源仍可能接受 A 的旧代次 |
| A 重入两次，释放一次后 B 获取 | B 失败，最后一层释放后 B 才成功 |
| 20 个使用不同 owner 的并发任务争抢 | 只有一个任务获得租约 |
| 多个请求错误地复用同一个 owner | 被识别为“可重入”；说明 owner 必须标识同一次持锁周期 |

配套实验位于 [redis-lease-lab](https://github.com/songdehuacool/songdehuacool.github.io/tree/main/examples/redis-lease-lab)。我使用逻辑时钟和互斥保护的共享状态实现教学模型，分别验证危险操作与修复机制。**2026-12-11，在 Go 1.23.2 / Linux amd64 环境运行 `go test -race -count=1 -v ./...`，10 个测试全部通过，竞态检测未报告问题。**

特别声明：这是**确定性协议时序模型**，并非真实 Redis 或 Redlock 的安全性证明；Redis Lua 执行、复制切换、网络丢包和性能数字都没有在这套模型中验证。生产环境必须再做固定服务端版本的集成和故障注入测试。

代码中的 `Resource.Write` 允许相同 token 多次写入，演示一般的代次顺序约束。前述 SQL 采用严格小于条件，演示每次授权只允许一次提交。两者的业务假设不同，实际实现应先确定每个授权周期允许的操作次数，再选择条件与幂等机制。

## 怎样根据业务决定做到哪一层

![Redis 租约、Go 协作式取消与数据库状态机或 fencing 三层职责图](/images/articles/redis-lock/safety-layers.svg)

*图 2：用 Redis 减少冲突；用 Go 生命周期控制后台任务；用数据侧原子约束守住业务不变量。三者并不是互相替代。*


| 业务需求 | 优先检查的保证 | 适合补充的验证 |
|---|---|---|
| 缓存重建、重复计算可容忍 | 单次竞争、合理 TTL、按 owner 释放 | 过期后重复计算是否仅增加成本 |
| 订单或库存状态更新 | 业务状态约束、事务与幂等 | 并发支付／关闭、重试、重复回调 |
| 长时间任务与异步工具 | 续期生命周期、取消与结果核对 | 续期超时、进程暂停、下游响应丢失 |
| 旧任务恢复会破坏新数据 | 资源端代次或版本约束 | 新代次提交后旧代次是否被拒绝 |
| 协调服务发生切换 | 复制、故障提升、状态恢复假设 | 主节点故障、数据未同步、节点重启 |

选型可以从业务不变量倒推。如果要求“已支付订单永远不能被超时任务改成已关闭”，就把这一条写成数据库条件和并发测试，再评估锁能减少哪些冲突。如果要求“邮件发送一次”，则需要评估下游幂等、结果查询与人工核对，单靠锁无法把网络结果未知变成已知。

## 原理与实验的边界

本篇所有订单、时刻和 token 都是合成示例。配套 Go 程序是教学时序模型，`Service.epoch` 只是本进程内的递增变量，**没有持久化、复制和共识保证**；它绝不是在 Redis 主从故障下安全生成 fencing token 的实现。文中的 SQL 展示单次业务提交约束，实际接入时必须根据业务主键、事务隔离级别、版本字段与幂等规则调整。

读者可以在 [GitHub 的可复现示例](https://github.com/songdehuacool/songdehuacool.github.io/tree/main/examples/redis-lease-lab) 查看测试。后续有关 Agent 工具执行的重复提交问题，也可以参考 [Agent 审批的双层幂等](/posts/agent-approval-idempotency/)；两篇文章讨论的是同一个原则：**锁、请求重试、业务事实约束属于不同的可靠性边界**。

### 延伸阅读

- [Redis 官方：Distributed Locks with Redis](https://redis.io/docs/latest/develop/clients/patterns/distributed-locks/)：加锁、Redlock、有效期与一致性假设。
- [Redis：SET 命令](https://redis.io/docs/latest/commands/set/) 与 [DELEX 命令](https://redis.io/docs/latest/commands/delex/)：单命令条件写入、按值比较释放。
- [Martin Kleppmann：How to do distributed locking](https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html)：过期客户端、fencing 与协调服务故障模型。
- [Redisson 锁与同步器说明](https://redisson.pro/docs/data-and-services/locks-and-synchronizers/)：具体客户端特性依版本核对。