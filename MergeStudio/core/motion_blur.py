"""Find individual frames with strong motion blur evidence inside face dropouts."""
import cv2
import numpy as np

CACHE_KEY = 'motion_blur_v4'
MAX_FACE_TRACK_SECONDS = .6
_ANGLES = np.arange(8) * np.pi / 8
_DIRECTIONS = np.stack((np.cos(_ANGLES), np.sin(_ANGLES)), axis=1).astype(np.float32)


def _detail(image, direction):
    dx = cv2.Sobel(image, cv2.CV_32F, 1, 0)
    dy = cv2.Sobel(image, cv2.CV_32F, 0, 1)
    x, y = direction
    return np.array([np.mean((x * dx + y * dy) ** 2), np.mean((x * dy - y * dx) ** 2)])


def _blurred_face_run(images, direction):
    """Require coherent displacement and loss of detail along it on every middle frame."""
    before, *middle, after = images
    reference = np.minimum(_detail(before, direction), _detail(after, direction))
    if np.min(reference) < 16:
        return False
    for frame in middle:
        along, across = _detail(frame, direction) / reference
        if along > .55 or across < .50 or along > across * .65:
            return False
    return True


def _face_run(images, face_box):
    boxes = [face_box(images[0]), face_box(images[-1])]
    if any(box is None for box in boxes):
        return False
    first, last = map(lambda box: np.asarray(box, dtype=np.float32), boxes)
    sizes = np.stack((first[2:] - first[:2], last[2:] - last[:2]))
    if sizes.min() < 24 or np.any(sizes.max(axis=0) > sizes.min(axis=0) * 1.4):
        return False
    motion = (last[:2] + last[2:] - first[:2] - first[2:]) / 2
    distance = np.linalg.norm(motion)
    if not .09 * sizes.min() <= distance <= 1.2 * sizes.min():
        return False
    crops = []
    for i, image in enumerate(images):
        t = i / (len(images) - 1)
        box = first * (1 - t) + last * t
        x, y = (box[:2] + box[2:]) / 2
        side = max(box[2:] - box[:2]) * .85
        h, w = image.shape[:2]
        if x-side/2 < 0 or y-side/2 < 0 or x+side/2 >= w or y+side/2 >= h:
            return False
        crop = cv2.getRectSubPix(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY),
                                (round(side), round(side)), (float(x), float(y)))
        crops.append(cv2.resize(crop, (80, 80), interpolation=cv2.INTER_AREA))
    return _blurred_face_run(crops, motion / distance)


def _streak_votes(gray, sigma, ratio, across_min, along_max):
    low = cv2.GaussianBlur(gray, (0, 0), sigma)
    gradients = [(cv2.Sobel(frame, cv2.CV_32F, 1, 0), cv2.Sobel(frame, cv2.CV_32F, 0, 1))
                 for frame in (gray, low)]
    height, width = gray.shape
    tiles = []
    for y in np.linspace(.08, .62, 3):
        for x in np.linspace(.05, .79, 5):
            region = np.s_[int(y * height):int((y + .24) * height),
                           int(x * width):int((x + .15) * width)]
            powers = []
            for dx, dy in gradients:
                dx, dy = dx[region], dy[region]
                cov = np.array([[np.mean(dx * dx), np.mean(dx * dy)],
                                [np.mean(dx * dy), np.mean(dy * dy)]])
                powers.append(np.sum((_DIRECTIONS @ cov) * _DIRECTIONS, axis=1))
            fine, coarse = powers
            if coarse.max() < 45:
                continue
            detail = (fine + 12) / (coarse + 12)
            across = np.roll(detail, 4)
            tiles.append((detail < ratio * across) & (across > across_min) & (detail < along_max))
    if len(tiles) < 8:
        return np.zeros(8)
    return np.mean(tiles, axis=0)


def _scene_streaks(frames):
    # A static image can have directional texture. Require a change close to each streak.
    thumbs = [cv2.resize(frame, (48, 27), interpolation=cv2.INTER_AREA).astype(np.float32)
              for frame in frames]
    coarse = {}

    def coarse_votes(index):
        if index not in coarse:
            coarse[index] = _streak_votes(frames[index].astype(np.float32), 4.8, .65, 2.2, 4.)
        return coarse[index]

    blurred = []
    for i, gray in enumerate(frames[1:-1], 1):
        change = max(np.mean(np.abs(thumbs[i] - thumbs[j])) for j in (i - 1, i + 1))
        if change < 3:
            blurred.append(False)
            continue
        if np.any(_streak_votes(gray, 2.4, .60, 1.65, np.inf) >= .58):
            blurred.append(True)
            continue
        # A weaker streak must persist on the same axis across two scales and a neighboring frame.
        fine = _streak_votes(gray.astype(np.float32), 2.4, .65, 2.2, 4.)
        nearby = np.maximum(coarse_votes(i - 1), coarse_votes(i + 1))
        blurred.append(bool(np.any((fine >= .50) & (coarse_votes(i) >= .45) & (nearby >= .55))))
    return blurred


def find_ranges(cap, candidates, fps, checkpoint, face_box=None):
    ranges = []
    position = None
    for item in candidates:
        if item['reason'] != 'dropout':
            continue
        start, end = item['start'], item['end']
        track_face = item['frames'] <= max(1, round(MAX_FACE_TRACK_SECONDS * fps))
        checkpoint()
        target = start - 1
        if position is not None and 0 <= target - position <= fps * 10:
            while position < target and cap.grab():
                position += 1
        if position != target:
            if not cap.set(cv2.CAP_PROP_POS_FRAMES, target):
                position = None
                continue
            position = target
        frames, images = [], []
        for _ in range(start - 1, end + 2):
            ok, image = cap.read()
            if not ok:
                position = None
                break
            position += 1
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            frames.append(cv2.resize(gray, (360, 202), interpolation=cv2.INTER_AREA))
            if track_face and face_box:
                height, width = image.shape[:2]
                scale = min(1., 960 / max(height, width))
                images.append(cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                              if scale < 1 else image)
        if len(frames) != item['frames'] + 2:
            continue
        if images and _face_run(images, face_box):
            ranges.append([start, end])
            continue
        for frame, blurred in enumerate(_scene_streaks(frames), start):
            if not blurred:
                continue
            if ranges and ranges[-1][1] == frame - 1:
                ranges[-1][1] = frame
            else:
                ranges.append([frame, frame])
    return ranges
