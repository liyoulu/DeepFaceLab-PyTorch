"""loss_window —— 曲线历史（model.loss_history）的窗口裁剪。

为什么要有它
------------
`loss_history` 每轮迭代一行（src/dst 两个 float），CPython 里约 128 B/行：

    4,146,939 行 ≈ 506 MB 常驻内存
    同一份 pickle 进 .dat 是 87 MB（dat 一共 129 MB，每次保存都要重写）

而界面最多只看 1 万点（`/loss-history` 只发最近 1000 点），所以只保留最近 `KEEP` 行。

下标 ↔ 迭代号
-------------
裁剪只从**头部**丢，因此要记住丢了多少：`loss_base_iter`。
窗口里下标 i 对应的迭代号 = `base + i`。

所有"用绝对迭代号去索引 loss_history"的地方必须改用 `window_slice()`：
    · mainscripts/Trainer.py 保存区间均值  loss_history[save_iter:iter]
    · models/ModelBase.py set_iter() 回滚  loss_history[:iter]
其余 `[-1]`、`[-100:]`、`lh_len//5` 这类相对取值不受影响。
"""

KEEP = 20000


def trim(history, base, keep=KEEP):
    """把 history 就地裁到最近 keep 行，返回新的 base（丢了多少行就加多少）。"""
    keep = max(1, int(keep))
    over = len(history) - keep
    if over > 0:
        del history[:over]
        return int(base) + over
    return int(base)


def window_slice(save_iter, iter, base, length):
    """迭代区间 [save_iter, iter) 落在当前窗口里的下标区间 (lo, hi)。

    区间整体落在窗口之前时返回 (0, 0)；窗口还没填满时 hi 夹到 length。
    """
    lo = max(0, int(save_iter) - int(base))
    hi = int(iter) - int(base)
    hi = min(hi, int(length))
    if hi < lo:
        hi = lo
    return lo, hi
