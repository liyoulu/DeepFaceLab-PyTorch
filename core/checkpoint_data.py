"""checkpoint_data —— 写进 `<模型>_data.dat` 的字段清单（唯一实现，便于单测）。

只放「瘦」字段：iter / options / loss_history / loss_base_iter / GPU 索引。

`sample_for_preview`（上一批预览样本）**故意不存**：
它唯一的作用是「重启后第一批预览还是上次那几张脸」；砍掉之后
`ModelBase.update_sample_for_preview()` 在 init 里发现它是 None，会自己重抽一批
（一次 `generate_next_samples()`，几百毫秒）。而它按 416/batch 4 实测占 42 MB，
512/batch 8 只会更大 —— `.dat` 从 129.3 MB 降到约 0.5 MB。

内存里的 `model.sample_for_preview` 不受影响，预览照常渲染；只是不再随 checkpoint 落盘。
"""


def model_data(iter, options, loss_history, loss_base_iter=0, gpu_indexes=None):
    return {
        'iter': int(iter),
        'options': options,
        'loss_history': loss_history,
        'loss_base_iter': int(loss_base_iter or 0),
        'sample_for_preview': None,
        'choosed_gpu_indexes': gpu_indexes,
    }
