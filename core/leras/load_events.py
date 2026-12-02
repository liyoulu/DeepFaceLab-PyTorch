# ── 存档加载失败登记（上游 4.1 load_events 的最小移植，批 T 6f62f77） ──────────
#
# 用途：本轮会话里只要发生过「存档在盘上但解析失败」这类加载失败，save()/备份
# 就不许再跑——否则训练跑起来之后，第一个 backup_interval 一到，磁盘上那份
# **可能还能救**的 .pth 就被随机初始化的权重复盖掉。
#
# 只登记 corrupt / shape 两类（会触发"随机初始化后覆盖存档"的）：
#   · corrupt  存档在盘上但解析失败（zip/pickle 坏档）
#   · shape    参数个数/形状对不上（架构变了或存档不属于这个模型）
# missing（首次训练本来就没有存档）不登记；优化器"部分加载跳过对不上的张量"
# 不登记——只有整份作废级别的失败才登记。
#
# 会话级：进程内累积，不落盘。修好存档后重启训练即清零。

_events = []


def emit_event(reason, module='', detail=''):
    _events.append({'reason': str(reason), 'module': str(module or '?'),
                    'detail': str(detail)})


def recent_events():
    return list(_events)


# ★ 优化器状态不算「会毁存档」的失败（上游 4c271cb7）：动量/二阶矩丢了顶多收敛
#   慢一点，权重不能丢。而 opt 的形状和参数列表绑死（改 archi / random_warp /
#   freeze 都会变），形状不匹配是**正常**情况——不排除的话，转换来的模型第一次
#   启动就记一条 shape，之后每次 save 都被挡，正确的 opt 永远写不出去，下次启动
#   还是同一份错的，无限循环（用户看到「每次都有这个提示」）。
_OPT_MODULES = ('src_dst_opt', 'GAN_opt', 'D_code_opt', 'opt', 'src_opt', 'dst_opt')


def blocking_modules():
    return sorted({e['module'] for e in _events
                   if e.get('reason') in ('corrupt', 'shape')
                   and str(e.get('module') or '') not in _OPT_MODULES})


def has_blocking_failures():
    return bool(blocking_modules())
