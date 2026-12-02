"""
Complete face detection + landmark + alignment pipeline.
Reference: Extractor/Extractor.py
"""
import sys
from pathlib import Path
import cv2, math
import numpy as np
import facelib
from facelib.LandmarksProcessor import get_transform_mat
from MergeStudio.core.detector.landmarks import landmark106to68

# Ensure project root is in sys.path for modelhub
_proj_root = str(Path(__file__).resolve().parent.parent.parent.parent)
if _proj_root not in sys.path:
    sys.path.insert(0, _proj_root)


# ── FaceMesh 468 canonical landmarks（用于 umeyama 仿射对齐）──
_FACEMESH_CANONICAL = np.float32([
  [0.4999769926, 0.6525340080], [0.5000259876, 0.5474870205], [0.4999740124, 0.6023719907],
  [0.4821130037, 0.4719790220], [0.5001509786, 0.5271559954], [0.4999099970, 0.4982529879],
  [0.4995230138, 0.4010620117], [0.2897120118, 0.3807640076], [0.4999549985, 0.3123980165],
  [0.4999870062, 0.2699189782], [0.5000230074, 0.1070500016], [0.5000230074, 0.6662340164],
  [0.5000159740, 0.6792240143], [0.5000230074, 0.6923480034], [0.4999769926, 0.6952779889],
  [0.4999769926, 0.7059339881], [0.4999769926, 0.7193850279], [0.4999769926, 0.7370190024],
  [0.4999679923, 0.7813709974], [0.4998160005, 0.5629810095], [0.4737730026, 0.5739099979],
  [0.1049069986, 0.2541409731], [0.3659299910, 0.4095759988], [0.3387579918, 0.4130250216],
  [0.3111200035, 0.4094600081], [0.2746579945, 0.3891310096], [0.3933619857, 0.4037060142],
  [0.3452340066, 0.3440110087], [0.3700940013, 0.3460760117], [0.3193219900, 0.3472650051],
  [0.2979030013, 0.3535910249], [0.2477920055, 0.4108099937], [0.3968890011, 0.8427550197],
  [0.2800979912, 0.3755999804], [0.1063100025, 0.3999559879], [0.2099249959, 0.3913530111],
  [0.3558079898, 0.5344060063], [0.4717510045, 0.6504039764], [0.4741550088, 0.6801919937],
  [0.4397850037, 0.6572290063], [0.4146170020, 0.6665409803], [0.4503740072, 0.6808609962],
  [0.4287709892, 0.6826909781], [0.3749710023, 0.7278050184], [0.4867169857, 0.5476289988],
  [0.4853009880, 0.5273950100], [0.2577649951, 0.3144900203], [0.4012230039, 0.4551720023],
  [0.4298189878, 0.5486149788], [0.4213519990, 0.5337409973], [0.2768959999, 0.5320569873],
  [0.4833700061, 0.4995869994], [0.3372119963, 0.2828829885], [0.2963919938, 0.2932429910],
  [0.1692949980, 0.1938139796], [0.4475800097, 0.3026099801], [0.3923900127, 0.3538879752],
  [0.3544900119, 0.6967840195], [0.0673049986, 0.7301050425], [0.4427390099, 0.5728260279],
  [0.4570980072, 0.5847920179], [0.3819740117, 0.6947109699], [0.3923889995, 0.6942030191],
  [0.2770760059, 0.2719320059], [0.4225519896, 0.5632330179], [0.3859190047, 0.2813640237],
  [0.3831030130, 0.2558400035], [0.3314310014, 0.1197140217], [0.2299239933, 0.2320029736],
  [0.3645009995, 0.1891139746], [0.2296220064, 0.2995409966], [0.1732870042, 0.2787479758],
  [0.4728789926, 0.6661980152], [0.4468280077, 0.6685270071], [0.4227620065, 0.6738899946],
  [0.4453079998, 0.5800659657], [0.3881030083, 0.6939610243], [0.4030390084, 0.7065399885],
  [0.4036290050, 0.6939530373], [0.4600419998, 0.5571390390], [0.4311580062, 0.6923660040],
  [0.4521819949, 0.6923660040], [0.4753870070, 0.6923660040], [0.4658280015, 0.7791900039],
  [0.4723289907, 0.7362259626], [0.4730870128, 0.7178570032], [0.4731220007, 0.7046259642],
  [0.4730330110, 0.6952779889], [0.4279420078, 0.6952779889], [0.4264790118, 0.7035399675],
  [0.4231620133, 0.7118459940], [0.4183090031, 0.7200629711], [0.3900949955, 0.6395729780],
  [0.0139539996, 0.5600340366], [0.4999139905, 0.5801470280], [0.4131999910, 0.6953999996],
  [0.4096260071, 0.7018229961], [0.4680800140, 0.6015349627], [0.4227289855, 0.5859850049],
  [0.4630799890, 0.5937839746], [0.3721199930, 0.4734140038], [0.3345620036, 0.4960730076],
  [0.4116710126, 0.5469650030], [0.2421759963, 0.1476759911], [0.2907769978, 0.2014459968],
  [0.3273380101, 0.2565270066], [0.3995099962, 0.7489210367], [0.4417279959, 0.2616760135],
  [0.4297649860, 0.1878340244], [0.4121980071, 0.1089010239], [0.2889550030, 0.3989520073],
  [0.2189369947, 0.4354109764], [0.4127820134, 0.3989700079], [0.2571350038, 0.3554400206],
  [0.4276849926, 0.4379609823], [0.4483399987, 0.5369360447], [0.1785600036, 0.4575539827],
  [0.2473080009, 0.4571939707], [0.2862670124, 0.4676749706], [0.3328279853, 0.4607120156],
  [0.3687559962, 0.4472069740], [0.3989639878, 0.4326549768], [0.4764100015, 0.4058060050],
  [0.1892410070, 0.5239239931], [0.2289620042, 0.3489509821], [0.4907259941, 0.5624009967],
  [0.4046700001, 0.4851329923], [0.0194690004, 0.4015640020], [0.4262430072, 0.4204310179],
  [0.3969930112, 0.5487970114], [0.2664699852, 0.3769770265], [0.4391210079, 0.5189579725],
  [0.0323139988, 0.6443569660], [0.4190540016, 0.3871549964], [0.4627830088, 0.5057469606],
  [0.2389789969, 0.7797449827], [0.1982209980, 0.8319380283], [0.1075500026, 0.5407550335],
  [0.1836100072, 0.7402570248], [0.1344099939, 0.3336830139], [0.3857640028, 0.8831539750],
  [0.4909670055, 0.5793780088], [0.3823849857, 0.5085729957], [0.1743990034, 0.3976709843],
  [0.3187850118, 0.3962349892], [0.3433640003, 0.4005969763], [0.3961000144, 0.7102169991],
  [0.1878850013, 0.5885379910], [0.4309870005, 0.9440649748], [0.3189930022, 0.8982850313],
  [0.2662479877, 0.8697010279], [0.5000230074, 0.1905760169], [0.4999769926, 0.9544529915],
  [0.3661699891, 0.3988220096], [0.3932070136, 0.3955370188], [0.4103730023, 0.3910800219],
  [0.1949930042, 0.3421019912], [0.3886649907, 0.3622840047], [0.3659619987, 0.3559709787],
  [0.3433640003, 0.3553569913], [0.3187850118, 0.3583400249], [0.3014149964, 0.3631560206],
  [0.0581329986, 0.3190760016], [0.3014149964, 0.3874490261], [0.4999879897, 0.6184340119],
  [0.4158380032, 0.6241959929], [0.4456819892, 0.5660769939], [0.4658440053, 0.6206409931],
  [0.4999229908, 0.3515239954], [0.2887189984, 0.8199459910], [0.3352789879, 0.8528199792],
  [0.4405120015, 0.9024189711], [0.1282940060, 0.7919409871], [0.4087719917, 0.3738939762],
  [0.4556069970, 0.4518010020], [0.4998770058, 0.9089900255], [0.3754369915, 0.9241920114],
  [0.1142100021, 0.6150220037], [0.4486620128, 0.6952779889], [0.4480200112, 0.7046320438],
  [0.4471119940, 0.7158080339], [0.4448319972, 0.7307940125], [0.4300119877, 0.7668089867],
  [0.4067870080, 0.6856729984], [0.4007380009, 0.6810690165], [0.3923999965, 0.6777030230],
  [0.3678559959, 0.6639189720], [0.2479230016, 0.6013330221], [0.4527699947, 0.4208499789],
  [0.4363920093, 0.3598870039], [0.4161640108, 0.3687139750], [0.4133859873, 0.6923660040],
  [0.2280180007, 0.6835719943], [0.4682680070, 0.3526710272], [0.4113619924, 0.8043270111],
  [0.4999890029, 0.4698250294], [0.4791539907, 0.4426540136], [0.4999740124, 0.4396370053],
  [0.4321120083, 0.4935889840], [0.4998860061, 0.8669170141], [0.4999130070, 0.8217290044],
  [0.4565489888, 0.8192009926], [0.3445490003, 0.7454389930], [0.3789089918, 0.5740100145],
  [0.3742929995, 0.7801849842], [0.3196879923, 0.5707379580], [0.3571549952, 0.6042699814],
  [0.2952840030, 0.6215809584], [0.4477500021, 0.8624770045], [0.4109860063, 0.5087230206],
  [0.3139509857, 0.7753080130], [0.3541280031, 0.8125529885], [0.3245480061, 0.7039929628],
  [0.1890960038, 0.6462999582], [0.2797769904, 0.7146580219], [0.1338230073, 0.6827009916],
  [0.3367680013, 0.6447330117], [0.4298839867, 0.4665219784], [0.4555279911, 0.5486229658],
  [0.4371140003, 0.5588960052], [0.4672879875, 0.5299249887], [0.4147120118, 0.3352199793],
])

def facemesh_to_align_mat(landmarks_468: np.ndarray, image_size: tuple) -> np.ndarray:
    """FaceMesh 468 点 → affine transform (umeyama)."""
    h, w = image_size[:2]
    dst = _FACEMESH_CANONICAL * (w, h)
    src = landmarks_468[:, :2].astype(np.float64) if landmarks_468.shape[1] >= 2 else landmarks_468.astype(np.float64)
    if src.shape[0] > 400:
        src = src[:400]
        dst = dst[:400]
    from core.mathlib.umeyama import umeyama
    T = umeyama(src, dst, True)
    return T[:2]


def _detect_faces_multi_angle(detector, image: np.ndarray, angles: list) -> list:
    """Detect faces after rotating image by each angle, merge unique detections."""
    h, w = image.shape[:2]
    all_detections = []
    for angle in angles:
        if angle == 0:
            rotated_img = image
        elif angle == 90:
            rotated_img = cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
        elif angle == 180:
            rotated_img = cv2.rotate(image, cv2.ROTATE_180)
        elif angle == 270:
            rotated_img = cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
        else:
            continue

        raw = detector.extract(rotated_img)
        if not raw:
            continue
        faces = raw[0] if isinstance(raw[0], list) else raw
        for face_rect in faces:
            l, t, r, b = face_rect[:4]
            if angle == 90:
                ol, ot, or_, ob = t, w - r, b, w - l
            elif angle == 180:
                ol, ot, or_, ob = w - r, h - b, w - l, h - t
            elif angle == 270:
                ol, ot, or_, ob = h - b, l, h - t, r
            else:
                ol, ot, or_, ob = l, t, r, b
            ol = max(0, int(ol)); ot = max(0, int(ot))
            or_ = min(w, int(or_)); ob = min(h, int(ob))
            if or_ > ol and ob > ot:
                all_detections.append((angle, ol, ot, or_, ob))
    # Deduplicate by IoU
    if not all_detections:
        return []
    all_detections.sort(key=lambda x: (x[3]-x[1])*(x[4]-x[2]), reverse=True)
    keep = []
    for d in all_detections:
        _, l1, t1, r1, b1 = d
        dup = False
        for k in keep:
            _, l2, t2, r2, b2 = k
            il = max(l1, l2); it = max(t1, t2)
            ir = min(r1, r2); ib = min(b1, b2)
            if ir > il and ib > it:
                inter = (ir-il)*(ib-it)
                union = (r1-l1)*(b1-t1) + (r2-l2)*(b2-t2) - inter
                if union > 0 and inter/union > 0.5:
                    dup = True; break
        if not dup:
            keep.append(d)
    return keep


def pad_for_detection(image, fraction: float = 0.06):
    """检测前给画面加一圈反射边，返回 (padded, dx, dy)。

    贴边/半张脸在画面里缺少上下文，检测器容易漏检或把框切在边界上。
    按边缘反射外扩一圈（BORDER_REFLECT）等于"让画面外的部分有东西可看"，
    检测完把坐标减去 (dx, dy) 即可回到原图坐标系。

    fraction 按短边比例取，0 = 不外扩。
    """
    if fraction <= 0:
        return image, 0, 0
    h, w = image.shape[:2]
    pad = int(round(min(h, w) * fraction))
    if pad <= 0:
        return image, 0, 0
    import cv2
    padded = cv2.copyMakeBorder(image, pad, pad, pad, pad, cv2.BORDER_REFLECT)
    return padded, pad, pad


def box_from_landmarks(landmarks, expand: float = 0.12):
    """用点云反算脸框：点云范围 + expand 余量（额头/下巴/脸颊留白）。

    检测器给的框常把头发、脖子、肩膀圈进来（贴边/大脸构图尤其明显），
    而 2d106 的点是"按五官"回归的，用它反算更贴合真实脸范围。
    """
    import numpy as np
    pts = np.asarray(landmarks, dtype=np.float32)
    if pts.ndim != 2 or pts.shape[0] < 3:
        return None
    x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
    x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    pad_x, pad_y = w * expand, h * expand
    return (x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y)


def detect_and_align(detector, landmarker, image: np.ndarray,
                     face_type_str: str = 'whole_face', fixed_window: int = 0,
                     margin: float = 0.4, detection_angles: list = None,
                     pad_fraction: float = 0.06):
    from .alignment import estimate_face
    padded_image, pad_dx, pad_dy = pad_for_detection(image, pad_fraction)
    scale_factor = 1.0
    working_image = padded_image
    if fixed_window > 0 and padded_image.shape[1] > fixed_window:
        scale_factor = padded_image.shape[1] / fixed_window
        working_image = cv2.resize(padded_image, (fixed_window, max(1, round(padded_image.shape[0]/scale_factor))),
                                   interpolation=cv2.INTER_AREA)
    angles = detection_angles or [0]
    if len(angles) > 1 or angles[0] != 0:
        face_list = [(box, None, angle) for angle, *box in
                     _detect_faces_multi_angle(detector, working_image, angles)]
    elif hasattr(detector, 'extract_with_kps'):
        face_list = [(box, kps, 0) for box, kps in detector.extract_with_kps(working_image)]
    else:
        raw = detector.extract(working_image)
        raw = raw[0] if raw and isinstance(raw[0], list) else raw
        face_list = [(box, None, 0) for box in raw]
    faces = []
    for rect, kps, angle in face_list:
        # Return detection coordinates to the input image BEFORE landmark cropping.
        rect = np.asarray(rect[:4],np.float32)*scale_factor - [pad_dx,pad_dy,pad_dx,pad_dy]
        if kps is not None:
            kps = np.asarray(kps,np.float32)*scale_factor - [pad_dx,pad_dy]
        face = estimate_face(landmarker, image, rect, face_type_str, margin, kps, angle)
        if face is not None:
            faces.append(face)
    # Padding can also hurt a boundary detection: one bounded retry without reflection.
    if not faces and pad_fraction > 0:
        return detect_and_align(detector,landmarker,image,face_type_str,fixed_window,
                                margin,detection_angles,pad_fraction=0)
    return faces


def align_from_rect(landmarker, image, rect, face_type_str='whole_face', margin: float = 0.15):
    from .alignment import estimate_face
    face = estimate_face(landmarker,image,rect,face_type_str,margin,manual=True)
    return [face] if face is not None else []


def apply_alignment(image: np.ndarray, face_data: dict) -> np.ndarray:
    mat = face_data.get('transform_mat')
    if mat is None:
        mat = get_transform_mat(face_data['landmarks'], face_data['out_size'],
                                face_data['face_type_enum'])
    return cv2.warpAffine(image, mat, (face_data['out_size'], face_data['out_size']),
                          flags=cv2.INTER_LANCZOS4)
