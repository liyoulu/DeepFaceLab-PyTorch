"""Training-to-UI preview envelope. Does not import models or Torch."""


def cache_update(message):
    """预览消息要写回 WebUI 缓存的那部分。

    曲线历史**不走这条消息**：训练循环每轮迭代 `update_cache({'iter', 'loss_history'})`
    直接传引用（`c2s` 是同进程的 `queue.Queue`、`trainerThread` 是线程，不 pickle）。
    以前预览 payload 里还多 `.copy()` 一份：`list.copy()` 是浅拷贝，414 万行实测
    31.6 MB 分配 + 28 ms 引用计数搬运，每批预览都来一次，而 `publish_preview()`
    和前端都不读它。

    这里保留「真带了才覆盖」的写法：万一还有人用旧接口送 loss_history 也照收，
    但**绝不能**在缺字段时写空列表——那会把曲线历史清空。
    """
    update = {'iter': message.get('iter', 0)}
    if message.get('loss_history'):
        update['loss_history'] = message['loss_history']
    return update


def publish_preview(message, webui):
    import cv2
    import numpy as np
    previews = message.get('previews') or []
    encoded = {}
    for name, bgr in previews:
        image = (np.clip(bgr, 0, 1) * 255).astype(np.uint8)
        ok, jpg = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if ok:
            encoded[name] = jpg.tobytes()
    if not encoded:
        return
    labels = {key: message.get(source, default) for key, source, default in (
        ('src_fnames', 'src_filenames', []), ('dst_fnames', 'dst_filenames', []),
        ('n_samples', 'n_samples', 0), ('n_cols', 'n_cols', 5),
        ('col_spec', 'col_spec', None), ('grade_name', 'grade_name', None),
        ('src_loss', 'src_loss', 0), ('dst_loss', 'dst_loss', 0),
        ('src_loss_vec', 'src_loss_vec', []), ('dst_loss_vec', 'dst_loss_vec', []))}
    webui.update_cache({'previews': encoded, 'preview_labels': labels,
                        'preview_meta': {key: message.get(key) for key in
                                         ('request_id', 'batch_id', 'batch_index', 'batch_total')}})
