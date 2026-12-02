"""Validated, frame-inclusive keep ranges shared by both export modes."""
def normalize_segments(rows, total=None):
    if rows is None:
        return None  # Legacy whole-video export, distinct from an empty edit.
    if not isinstance(rows, list) or not 0 < len(rows) <= 512:
        raise ValueError('没有可导出的片段，或片段数量超过 512')
    clean = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('片段格式无效')
        start, end = row.get('start'), row.get('end')
        if (type(start) is not int or type(end) is not int or start < 0 or end < start
                or total is not None and end >= total):
            raise ValueError('片段帧号无效或超出视频范围')
        clean.append({'start':start, 'end':end})
    result = []
    for row in sorted(clean, key=lambda s:s['start']):
        if result and row['start'] <= result[-1]['end'] + 1:
            result[-1]['end'] = max(result[-1]['end'], row['end'])
        else:
            result.append(row)
    return result


def normalize_edit_segments(rows, total=None):
    """Disjoint output plan; explicit original protection wins on overlap.

    Missing mode preserves existing projects' swap behavior. Keep-union and
    processing mode are separate so audio never loses an original-only range.
    """
    normalize_segments(rows, total)  # Strict frame validation, including bools.
    if rows is None:
        return None
    if any(row.get('mode', 'swap') not in ('swap', 'original') for row in rows):
        raise ValueError('未知的片段处理方式')
    if any(row.get('person_mode') not in (None, 'single', 'multi', 'unknown') for row in rows):
        raise ValueError('未知的片段人物模式')
    edges = sorted({edge for row in rows for edge in (row['start'], row['end'] + 1)})
    result = []
    for start, stop in zip(edges, edges[1:]):
        cover = [row for row in rows if row['start'] <= start and row['end'] >= stop - 1]
        if not cover:
            continue
        original = any(row.get('mode') == 'original' for row in cover)
        person_mode = next((mode for mode in ('multi', 'unknown', 'single')
                            if any(row.get('person_mode') == mode for row in cover)), None)
        if (result and result[-1]['end'] + 1 == start and
                (result[-1].get('mode') == 'original') == original and
                result[-1].get('person_mode') == person_mode):
            result[-1]['end'] = stop - 1
        else:
            row = {'start': start, 'end': stop - 1}
            if original:
                row['mode'] = 'original'
            if person_mode is not None:
                row['person_mode'] = person_mode
            result.append(row)
    if len(result) > 512:
        raise ValueError('片段重叠产生过多边界，请简化剪辑')
    return result


def intersect_chunks(chunks, rows):
    """Only extract/encode portions retained by the edit, in source order."""
    rows = normalize_segments(rows)
    if rows is None:
        return chunks
    return [(max(start, row['start']), min(end, row['end']))
            for start, end in chunks for row in rows
            if max(start, row['start']) <= min(end, row['end'])]


def audio_trim_filter(rows, fps):
    """Sample-accurate audio ranges with consecutive timestamps, output [a]."""
    rows = normalize_segments(rows)
    if not rows or fps <= 0:
        raise ValueError('音频剪辑需要有效片段与帧率')
    if len(rows) == 1:
        row = rows[0]
        return f"[1:a:0]atrim=start={row['start']/fps:.9f}:end={(row['end']+1)/fps:.9f},asetpts=PTS-STARTPTS[a]"
    parts = [f"[1:a:0]asplit={len(rows)}"+''.join(f'[s{i}]' for i in range(len(rows)))]
    parts += [f"[s{i}]atrim=start={row['start']/fps:.9f}:end={(row['end']+1)/fps:.9f},asetpts=PTS-STARTPTS[t{i}]"
              for i, row in enumerate(rows)]
    parts.append(''.join(f'[t{i}]' for i in range(len(rows)))+f'concat=n={len(rows)}:v=0:a=1[a]')
    return ';'.join(parts)
