"""Cancellable CPU analysis and non-destructive repair previews."""
from collections import Counter
from contextlib import closing
import json
import math
import shutil
import time
import threading
import subprocess
import uuid
from pathlib import Path

import cv2
import numpy as np

from . import merge_diagnostics as diag, repair_store
from .identity_policy import profiles, identify
from .no_face_scan import wait_for_no_face_scan

LOCK = threading.RLock()
STOPS = {}
COUNTS = {}

# 诊断用来自我校准的常数：参考脸从片段自身聚类得出，不要求用户传参考。
CLUSTER_SIM = .45      # 同一簇的余弦下限
MIN_CLUSTER = 3        # 少于这么多帧就不足以当“主要人物”
SCAN_MARGIN = .10      # “捞回漏判”比自动判定再放宽多少


class Cancelled(Exception):
    pass


def _session_on_cuda(detector):
    """modelhub 封装的检测会话是否真的落在 CUDA 上（封装里可能还有一层 .sess）。"""
    session = getattr(detector, '_sess', None)
    session = getattr(session, 'sess', session)
    try:
        return 'CUDAExecutionProvider' in list(session.get_providers())
    except AttributeError:
        return False


def _enable_cuda_dlls():
    """让 ORT 的 CUDA 后端能找到 cuDNN（分析的显卡路径与无脸扫描调用）。

    cuDNN 9 的 cudnn64_9.dll 会在 PATH 里查 cudnn_graph64_9.dll 等子库；
    光把 DLL 复制进 onnxruntime/capi 是不够的，必须把该目录加进搜索路径。

    torch 必须在改搜索路径之前导入：capi 目录一旦排到 PATH 最前，之后第一次
    `import torch` 会把自己 cudnn_cnn64_9.dll 的依赖解析到 capi 里不配套的版本，
    以 WinError 127 失败。分析主循环正是这个顺序（先启用显卡，走到 facelib 才导入
    torch），在全新进程里必崩；服务进程因启动时已加载 torch 而不暴露。
    """
    try:
        import torch  # noqa: F401
    except Exception:
        pass            # 没有 torch 或 torch 自己起不来：保持原有行为
    import os
    from pathlib import Path
    import onnxruntime
    capi = str(Path(onnxruntime.__file__).resolve().parent / 'capi')
    if capi not in os.environ.get('PATH', '').split(os.pathsep):
        os.environ['PATH'] = capi + os.pathsep + os.environ.get('PATH', '')
    try:
        os.add_dll_directory(capi)
    except (AttributeError, OSError):
        pass


def check(stop):
    wait_for_no_face_scan(stop)
    if stop.is_set():
        raise Cancelled('任务已取消')


def has_active_work():
    with LOCK:
        return bool(STOPS)


def active_progress():
    with LOCK:
        job_key = next((key for key, stop in STOPS.items() if not stop.is_set()), None)
    if not job_key:
        return None
    jid, _, pid = job_key.partition(':')
    try:
        if pid:
            meta = json.loads(plan_path(jid, pid).read_text(encoding='utf-8'))
            label = '修复预检'
        else:
            meta = diag.read_job(jid)
            label = '换脸目标匹配' if meta.get('settings', {}).get('survey') else '人物分析'
    except (OSError, ValueError):
        return None
    if meta.get('status') == 'running':
        return dict(label=label, progress=meta.get('progress'), done=meta.get('done'), total=meta.get('total'))
    return None


def frame_count(video, stop, bounded=False):
    """Do not decode a whole long video just to diagnose a selected interval.

    A declared/exact cached count is preferred. For a bounded diagnostic only,
    container estimates limit the range; every requested frame is then actually
    decoded and any failure is recorded as unknown. Export keeps its separate,
    exact frame validation and never consumes this estimate.
    """
    from .export_pipeline import _FFPROBE
    key = diag.source_key(video)
    with LOCK:
        if key in COUNTS:
            return COUNTS[key]
    for decode in (False,True):
        if decode and bounded:
            check(stop)
            capture=cv2.VideoCapture(video)
            try:estimate=capture.get(cv2.CAP_PROP_FRAME_COUNT)
            finally:capture.release()
            if math.isfinite(estimate) and estimate>0:
                return int(estimate)  # Never cache an estimate as a verified count.
        command=[_FFPROBE,'-v','error','-select_streams','v:0']
        if decode:command+=['-count_frames']
        command+=['-show_entries','stream=nb_frames,nb_read_frames','-of','json',video]
        process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            while True:
                check(stop)
                try:
                    output,_=process.communicate(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if process.returncode:
                raise ValueError('无法读取视频帧数')
            data=json.loads(output)['streams'][0]
            try:count=int(data.get('nb_read_frames' if decode else 'nb_frames') or 0)
            except ValueError:count=0
            if count>0:
                with LOCK:
                    COUNTS[key]=count
                    if len(COUNTS)>32:COUNTS.pop(next(iter(COUNTS)))
                return count
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    raise ValueError('无法确认视频实际帧数')


def start(video, settings):
    with LOCK:
        if STOPS:
            raise ValueError('已有诊断或修复预检正在运行，请先完成或取消')
        meta = diag.create_job(video, settings)
        stop = STOPS[meta['id']] = threading.Event()
        threading.Thread(target=_run, args=(meta['id'],stop),daemon=True,name='merge-analysis').start()
    return public_job(meta)


def public_job(meta):
    return {k:v for k,v in meta.items() if k not in ('settings','auto_person')}


def auto_person(staged):
    """Cluster the clip's own faces and return its dominant person.

    No user-supplied reference: the clip is its own reference. The match
    threshold is self-calibrated from the cluster's cohesion, so a tighter
    clip gets a tighter threshold.
    """
    clusters=[]
    for key in sorted(staged):
        vector=staged[key]
        for cluster in clusters:
            if float(vector @ (cluster['sum']/cluster['n'])) >= CLUSTER_SIM:
                cluster['sum']=cluster['sum']+vector
                cluster['n']+=1
                cluster['members'].append(key)
                break
        else:
            clusters.append({'sum':vector.copy(),'n':1,'members':[key]})
    if not clusters:
        return None
    cluster=max(clusters,key=lambda c:c['n'])
    if cluster['n']<MIN_CLUSTER:
        return None
    centroid=cluster['sum']/cluster['n']
    centroid=centroid/np.linalg.norm(centroid)
    cohesion=float(np.median([float(staged[k] @ centroid) for k in cluster['members']]))
    match=min(.50,max(.35,cohesion-.08))
    return {'person_id':'auto','size':cluster['n'],'cohesion':round(cohesion,3),
            'match':round(match,3),'scan':round(max(.30,match-SCAN_MARGIN),3),
            'embedding':centroid.tolist()}


def apply_auto(conn, staged, person, model):
    """Write the automatic assignment; a face below the threshold stays unmatched."""
    if not model:
        return 0
    centroid=np.asarray(person['embedding'],np.float32)
    applied=0
    for (frame, fi), vector in sorted(staged.items()):
        score=float(vector @ centroid)
        if score < person['match']:
            continue
        conn.execute('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',
                     (model,person['person_id'],frame,fi))
        conn.execute('INSERT OR REPLACE INTO identity_evidence VALUES(?,?,?)',(frame,fi,
            json.dumps(dict(status='matched',model=model,person_id=person['person_id'],
                            assignment_source='auto_reference',score=round(score,4)))))
        applied+=1
    conn.commit()
    return applied


def _collect_candidates(conn, staged):
    """survey 收尾：把全片特征聚成候选身份，交给"点模型自动绑定"。

    每个候选给出现帧数、内聚度和至多 5 张角度分散的代表脸（frame/faceIdx/rect/quality），
    UI 用 frame+rect 走 /sequence/face 取缩略图，绑定时的参考 embedding 直接取自
    identity_vectors，不再解码视频。
    """
    clusters=[]
    for key in sorted(staged):
        vector=staged[key]
        for cluster in clusters:
            if float(vector @ (cluster['sum']/cluster['n'])) >= CLUSTER_SIM:
                cluster['sum']=cluster['sum']+vector
                cluster['n']+=1
                cluster['members'].append(key)
                break
        else:
            clusters.append({'sum':vector.copy(),'n':1,'members':[key]})
    for cluster in clusters:
        cluster['frame_count'] = len({frame for frame, _ in cluster['members']})
    clusters.sort(key=lambda c:c['frame_count'],reverse=True)
    out=[]
    for cluster in clusters[:3]:
        if cluster['frame_count']<MIN_CLUSTER:
            continue
        centroid=cluster['sum']/cluster['n']
        centroid=centroid/np.linalg.norm(centroid)
        members=sorted(cluster['members'],key=lambda k:-float(staged[k]@centroid))
        faces=[];seen=[]
        for frame,fi in members:
            vector=staged[(frame,fi)]
            if any(float(vector@v)>=.9 for v in seen):
                continue
            seen.append(vector)
            row=conn.execute('SELECT face_rect FROM face_data WHERE frame_idx=? AND face_idx=?',(frame,fi)).fetchone()
            if not row:
                continue
            vector=conn.execute('SELECT embedding,quality FROM identity_vectors WHERE frame_idx=? AND face_idx=?',(frame,fi)).fetchone()
            faces.append(dict(frame=frame,faceIdx=fi,rect=json.loads(row[0]),
                              quality=round(float(vector[1]),1) if vector else None,
                              embedding=json.loads(vector[0]) if vector else None))
            if len(faces)>=5:
                break
        if not faces:
            continue
        out.append(dict(count=cluster['frame_count'],
                        cohesion=round(float(np.median([float(staged[k]@centroid) for k in cluster['members']])),3),
                        faces=faces))
    return out


def merge_evidence_into_records(conn, stop, *, reapply=False, validate=None, batch_size=256):
    """合并已提交的证据，仅在收尾事务成功提交后返回帧状态统计。"""
    if conn.in_transaction:
        raise RuntimeError('分析收尾需要独立事务')
    if not 1 <= batch_size <= 256:
        raise ValueError('分析收尾批大小须在 1 到 256 之间')

    def check_cancelled():
        # 收尾持有写锁时只读取消标志，避免等待无脸扫描。
        if stop.is_set():
            raise Cancelled('任务已取消')

    summary = Counter()
    last_frame = None
    check_cancelled()
    # 沿用分析和回放连接的默认 5 秒锁等待。
    conn.execute('BEGIN IMMEDIATE').close()
    try:
        with closing(conn.cursor()) as reader, closing(conn.cursor()) as writer:
            while True:
                check_cancelled()
                if last_frame is None:
                    reader.execute('SELECT frame_idx,payload FROM records ORDER BY frame_idx LIMIT ?',
                                   (batch_size,))
                else:
                    reader.execute('SELECT frame_idx,payload FROM records WHERE frame_idx>? '
                                   'ORDER BY frame_idx LIMIT ?', (last_frame, batch_size))
                rows = reader.fetchall()
                if not rows:
                    break
                frames = [frame for frame, _ in rows]
                placeholders = ','.join('?' for _ in frames)
                evidence_rows = reader.execute(
                    f'SELECT frame_idx,face_idx,payload FROM identity_evidence WHERE frame_idx IN ({placeholders})',
                    frames).fetchall()
                evidence_by_face = {(frame, face): payload for frame, face, payload in evidence_rows}
                updates = []
                for frame, payload in rows:
                    record = json.loads(payload)
                    if int(record['frame_idx']) != frame:
                        raise ValueError(f'分析记录帧号与数据库键不一致：{frame}')
                    record['frame_idx'] = frame
                    for face in record['faces']:
                        key = (frame, face['face_idx'])
                        if key not in evidence_by_face:
                            continue
                        evidence = json.loads(evidence_by_face[key])
                        if reapply:
                            for field in ('model', 'person_id', 'score', 'margin', 'candidates',
                                          'threshold', 'continuity_score', 'anchors', 'track_id', 'neighbour_anchors'):
                                if field not in evidence:
                                    face.pop(field, None)
                        face.update(evidence)
                    status = record['status'] = diag.frame_status(record, record['faces'])
                    summary[status] += 1
                    updates.append((json.dumps(record, ensure_ascii=False), frame))
                # 两个 SELECT 均已取尽，写回同表后再按实际末帧键取下一页。
                writer.executemany('UPDATE records SET payload=? WHERE frame_idx=?', updates)
                last_frame = frames[-1]
        if validate is not None:
            validate()
        check_cancelled()
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return dict(summary)


class LazyFrames(dict):
    """Read source images on demand; write JPEGs only for callers that need a path."""
    DRIFT = 48   # 顺序读能覆盖的最大间隔：长 GOP 一次寻址要从上一个关键帧重解几十帧
    def __init__(self,video,folder,check=lambda:None):
        super().__init__()
        self._video=str(video);self._folder=Path(folder);self._check=check;self._cap=None
        self._next_frame = None
    def get(self,frame,default=None):
        path=self._folder/f'{int(frame):08d}.jpg'
        if path.is_file(): return path
        cached=super().get(frame)
        if cached is not None: return cached
        try:
            image = self.read(frame)
            if image is None:
                return default
            self._folder.mkdir(parents=True,exist_ok=True)
            if not cv2.imwrite(str(path),image,[cv2.IMWRITE_JPEG_QUALITY,95]):
                return default
            super().__setitem__(frame,path)
            return path
        except Exception:
            return default
    def _grab_until(self, frame):
        """顺序 grab 推进游标到 frame（不含）。中途失败返回 False，调用方改走寻址。"""
        try:
            while self._next_frame < frame:
                if not self._cap.grab():
                    return False
                self._next_frame += 1
            return self._next_frame == frame
        except cv2.error:
            return False
    def read(self,frame):
        self._check()
        frame = int(frame)
        if self._cap is None:
            self._cap = cv2.VideoCapture(self._video)
        if self._next_frame != frame:
            # 小间隔用顺序读跨越（grab 只解不转），大间隔才真正寻址——
            # 邻帧复认按帧序处理目标时，来回小幅寻址曾是整段分析的主要耗时。
            if not (self._next_frame is not None and 0 < frame - self._next_frame <= self.DRIFT
                    and self._grab_until(frame)):
                if not self._cap.set(cv2.CAP_PROP_POS_FRAMES, frame):
                    self.close()
                    return None
            self._next_frame = frame
        ok, image = self._cap.read()
        if not ok:
            self.close()
            return None
        self._next_frame = frame + 1
        return image
    def close(self):
        if self._cap is not None:
            try: self._cap.release()
            except Exception: pass
            self._cap=None
        self._next_frame = None


def prune_frames(root=None,keep_running=True):
    """清掉历史任务残留的诊断帧目录（立项目标：这些帧图本不该存在）。

    2026-11-07 之前每次分析都会逐帧写 q95 全分辨率 JPEG 且从不清理；
    现在帧只在闪断恢复/修复预案用到时按需抽取，这个函数兜底清理存量。
    """
    base=Path(root) if root else diag.ROOT
    try:
        jobs=[p for p in base.iterdir() if p.is_dir() and (p/'job.json').is_file()]
    except OSError:
        return
    for job in jobs:
        frames=job/'frames'
        if not frames.is_dir():
            continue
        try:
            meta=json.loads((job/'job.json').read_text(encoding='utf8'))
            if keep_running and meta.get('status')=='running':
                continue
            import shutil
            shutil.rmtree(str(frames),ignore_errors=True)
        except (OSError,ValueError):
            continue


def scan_person(meta, people):
    """Who '捞回漏判' is allowed to recover, and at what floor."""
    person=meta.get('auto_person')
    if person:
        return {'person_id':person['person_id'],'model':person.get('model',''),
                'embedding':person['embedding'],'scan':person.get('scan',.30)}
    if len(people)==1:
        pid,row=next(iter(people.items()))
        return {'person_id':pid,'model':row['model'],
                'embedding':np.mean(row['references'],axis=0).tolist(),
                'scan':max(.30,meta['settings'].get('identity_threshold',.5)-SCAN_MARGIN)}
    return None


def cancel(jid):
    diag.read_job(jid)
    with LOCK:
        for key, stop in STOPS.items():
            if key == jid or key.startswith(jid+':'):
                stop.set()


def _run(jid, stop):
    try:
        check(stop)
        analyze(jid,stop)
        # 排队的重放（导入体检未完就绑了人物）：体检一完成就按当时的人物出正式结论。
        meta=diag.read_job(jid)
        chained=meta.get('replay_to')
        if chained and meta.get('status')=='complete':
            from .identity_plan import _replay
            diag.update_job(jid,replay_to=None,status='running',phase='replay',replaying=True,done=0,total=0,progress=0)
            try:
                _replay(jid,chained,stop)
            except Cancelled:
                diag.update_job(jid,status='cancelled')
    except Cancelled:
        diag.update_job(jid,status='cancelled')
    except Exception as error:
        diag.update_job(jid,status='error',error=f'{type(error).__name__}: {error}')
    finally:
        stop.set()
        with LOCK: STOPS.pop(jid,None)


def analyze(jid, stop):
    from .detector.factory import DetectorFactory, LandmarkFactory, get_device_info
    from xlib.onnxruntime import get_cpu_device_info
    from .export_pipeline import _identity_crop, _init_db, threshold_for_frame
    from .face_embedder import AnalysisEmbeddingCache, compute_embedding
    from .identity_continuity import MotionCache, recover_identity_gaps
    from .identity_clusters import cluster_anchor_pass
    from .identity_plan import calibrated_second_pass
    meta = diag.read_job(jid)
    video, settings = meta['identity'][0], meta['settings']

    def validate_source():
        if diag.source_identity(video) != meta['identity']:
            raise ValueError('分析期间源视频发生改变，结果失效')

    prepared = settings.get('purpose') == 'identity_plan'
    # survey：无人物/模型的导入即体检。不落诊断帧、不盖自动参考、不做闪断恢复——
    # 这些留到绑定人物后的 L1/L2 重放（identity_plan.replay）按需补。
    survey = bool(settings.get('survey'))
    embedding_cache = (AnalysisEmbeddingCache(compute_embedding)
                       if prepared and not survey and settings.get('analysis_mode') == 'light' else None)
    first_pass_embedding = embedding_cache.remember if embedding_cache else compute_embedding
    diag.update_job(jid,phase='preflight')
    count = frame_count(video,stop,bounded=settings.get('end') is not None)
    start, end = settings.get('start',0), settings.get('end',count-1)
    if start < 0 or end < start or end >= count:
        raise ValueError(f'诊断范围超出可读取范围，视频报告共 {count} 帧')
    people = profiles(settings.get('face_db',{}),settings.get('face_model_map',{}),diag.source_key(video))
    # 用户原始参考（enrich 扩充之前）留一份：阈值校准的锚点分与防漂移下限都以它为准。
    original_refs = {pid: np.asarray(row['references'], np.float32) for pid, row in people.items()}
    threshold = settings.get('identity_threshold',.5)
    from .segment_people import mode_at
    segments = settings.get('cut_segments',[])
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise ValueError('无法读取源视频')
    frames = None
    motion_cache = None
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError('无法确认源视频帧率')
        repair_state = repair_store.read(video)
        diag.update_job(jid,total=end-start+1,fps=fps,start=start,end=end,phase='analysis',
                        revision=repair_state['revision'])
        check(stop)
        # 诊断是逐帧审计：CPU 约 4.8 秒/帧（601 帧 ≈ 48 分钟），
        # GPU 约 0.33 秒/帧（≈ 3 分钟）。默认跟随设备，
        # 但保留 force_cpu（与训练/换脸争显存时可强制回 CPU）。
        # 实测结论：用 get_device_info()（CUDA 对象）在 CUDA provider 加载失败时
        # 会走病态回退路径（detect 从 80ms 耐到 4.2s）。因此固定用 CPU，
        # 并且以后要用 GPU 必须先确认 session.get_providers() 真的含 CUDA。
        # GPU 只用于诊断（运出/换脸/训练仍走 CPU，数值不变）。
        # 实测：CUDA 16ms/帧 vs CPU 1.6s/帧。settings.force_cpu 可强制回 CPU。
        # 诊断检测器默认 TinyMog（skill 选型：真实片源三段 58/60 召回第一、作者默认；
        # YoloV8Face 真实片源 37/60 已弃用）。显式传别的照样支持。
        _det_name = settings.get('detector') or 'TinyMog'
        _lm_name = settings.get('landmarker', 'insightface-2d106det')
        detector = landmarker = None
        from . import face_embedder
        face_embedder.prefer_cuda(not settings.get('force_cpu'))   # 特征会话跟随诊断设备（CPU 时维持 CPU）
        if settings.get('force_cpu'):
            device = get_cpu_device_info()
            print('[Analysis] 诊断使用 CPU（force_cpu）', flush=True)
        else:
            try:
                _enable_cuda_dlls()
                device = get_device_info()
                detector = DetectorFactory.create(_det_name, device)
                landmarker = LandmarkFactory.create(_lm_name, device)
                # GPU 会话必须真的在 CUDA 上：provider 加载失败会走病态回退（单帧 80ms→4.2s）
                if not _session_on_cuda(detector):
                    raise RuntimeError('会话未落在 CUDA')
                print('[Analysis] 诊断使用 GPU', flush=True)
            except Exception as exc:
                detector = landmarker = None
                device = get_cpu_device_info()
                print('[Analysis] GPU 不可用（%s），回退 CPU' % exc, flush=True)
        if detector is None:
            detector = DetectorFactory.create(_det_name, device)
            landmarker = LandmarkFactory.create(_lm_name, device)
        folder = diag.job_path(jid)/'frames'
        # 立项目标：分析不批量落帧图。顺手清掉旧版本分析残留的存量（修复预案已改为按需抽取）。
        prune_frames()
        database = diag.job_path(jid)/'analysis.sqlite'
        _init_db(database).close()
        corrections={}
        dfl_geometry=False
        if prepared:
            from .alignment_corrections import read as read_alignment
            corrections=read_alignment(video)
            aligned=__import__('pathlib').Path(video).parent/__import__('pathlib').Path(video).stem/'aligned'
            if settings.get('config',{}).get('detect_mode')=='skip_dfl' and aligned.is_dir():
                from .export_pipeline import _stage2_read_dfl_aligned
                _stage2_read_dfl_aligned(aligned,aligned.parent,database,lambda *_:check(stop),stop,require_frames=False)
                dfl_geometry=True
        index = LazyFrames(video,folder,lambda:check(stop))
        # 无脸扫描已逐帧看过一遍素材：扫描看得到脸而本分析没检出的帧，换一把检测器
        # 当场重检一次（身份仍走下方正常判定，不放宽）。实测（32501 帧基准素材 60 帧
        # 抽样）：这些帧 YOLOv8 全分辨率也检不出，RetinaFace_10g@工作分辨率找回 67%。
        # 没有扫描证据或扫描版本不同时跳过，行为与旧版一致。
        scan_faces = None
        retry_detector = None
        try:
            import sqlite3 as _sqlite3
            from .project_document import fingerprint as _fingerprint
            from .scan_candidates import status as _scan_status
            from .scan_evidence import Evidence
            scan_store = diag.ROOT / 'scan-evidence' / (_fingerprint(video) + '.sqlite')
            if scan_store.exists():
                with Evidence(_fingerprint(video), scan_store.parent) as evidence_store:
                    scan_rows = evidence_store.frames(count)
                scan_faces = {frame for frame, row in enumerate(scan_rows)
                              if row is not None and _scan_status(row) == 'face'}
        except (OSError, ValueError, KeyError, _sqlite3.Error):
            scan_faces = None
        staged = {}
        shots=[]
        cap.set(cv2.CAP_PROP_POS_FRAMES,start)
        summary = None
        with closing(__import__('sqlite3').connect(database)) as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS identity_evidence(frame_idx INTEGER,face_idx INTEGER,payload TEXT,PRIMARY KEY(frame_idx,face_idx))')
            if prepared:
                conn.execute('CREATE TABLE identity_vectors(frame_idx,face_idx,embedding,quality)')
                conn.execute('CREATE INDEX IF NOT EXISTS ix_identity_vectors_frame ON identity_vectors(frame_idx, face_idx)')
            stride=int(settings.get('survey_stride') or 1) if survey else 1
            sampled_total=((end-start+1)+stride-1)//stride if stride>1 else (end-start+1)
            sampled_done=0
            # Stable single-face stretches use sparse appearance samples. Motion still
            # has to agree before any unsampled face inherits an identity.
            sparse_identity = (prepared and not survey and len(people) == 1 and not segments and end-start >= 8
                               and settings.get('sparse_identity', True))
            from .project_analysis import overlap
            previous_single = None
            stable_frames = 0
            last_identity_frame = start - 1
            pending_records = []

            def save_frame_record(frame, record):
                pending_records.append(dict(record, frame_idx=frame))
                if len(pending_records) == 32:
                    diag.save_records(jid, pending_records)
                    pending_records.clear()

            stats = Counter()
            light = (settings.get('analysis_mode') == 'light' and prepared and not survey
                     and bool(people) and not dfl_geometry)
            face_type = settings.get('config', {}).get('face_type', 'whole_face')

            def detect_frame(frame, image):
                started = time.perf_counter()
                result = detect_geometry(frame, image)
                stats['detection_seconds'] += time.perf_counter() - started
                return result

            def detect_geometry(frame, image):
                nonlocal retry_detector
                scale = min(1.,720/image.shape[0])
                working = cv2.resize(image,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA) if scale<1 else image
                angles=next((r.get('angles',[0]) for r in settings.get('angle_segments',[]) if r['start']<=frame<=r['end']),[0])
                protected=prepared and any(r['start']<=frame<=r['end'] for r in settings.get('original_ranges',[]))
                stored=conn.execute('SELECT face_idx,face_rect,landmarks,transform_mat,out_size FROM face_data WHERE frame_idx=? ORDER BY face_idx',(frame,)).fetchall() if dfl_geometry else []
                if protected:
                    faces,evidence=[],dict(status='original',raw_detections=0,valid_alignments=0,error='')
                elif stored:
                    faces=[dict(_face_idx=i,face_rect=json.loads(rect),landmarks=np.asarray(json.loads(points),np.float32)*scale,transform_mat=np.asarray(json.loads(mat)),out_size=size,_dfl=True) for i,rect,points,mat,size in stored]
                    # Stored geometry is already in source coordinates.
                    for f in faces: f['face_rect']=[v*scale for v in f['face_rect']]
                    evidence=dict(status='matched',raw_detections=len(faces),valid_alignments=len(faces),error='')
                else:
                    stats['detection_frames'] += 1
                    faces, evidence = diag.detect_evidence(detector,landmarker,working,
                        face_type_str=settings.get('config',{}).get('face_type','whole_face'),
                        margin=settings.get('config',{}).get('face_margin',.4), detection_angles=angles)
                    if (not faces and evidence.get('status') == 'not_detected'
                            and scan_faces and frame in scan_faces):
                        if retry_detector is None:
                            retry_detector = DetectorFactory.create('RetinaFace_10g', device)
                        faces, evidence = diag.detect_evidence(retry_detector,landmarker,working,
                            face_type_str=settings.get('config',{}).get('face_type','whole_face'),
                            margin=settings.get('config',{}).get('face_margin',.4), detection_angles=angles)
                        if faces:
                            evidence['evidence_source'] = 'scan_retry'
                if scale<1:
                    for face in faces:
                        face['landmarks'] = np.asarray(face['landmarks'])/scale
                        face['face_rect'] = [float(v)/scale for v in face['face_rect']]
                        face['transform_mat'] = np.asarray(face['transform_mat']).copy()
                        if not face.get('_dfl'): face['transform_mat'][:,:2] *= scale
                return faces, evidence

            def light_eligible(frame):
                if (str(frame) in corrections or str(frame) in repair_state['frames']
                        or str(frame) in settings.get('identity_exclusions', {})):
                    return False
                for key in ('original_ranges', 'angle_segments', 'identity_threshold_ranges', 'cut_segments'):
                    if any(row['start'] - 1 <= frame <= row['end'] + 1 for row in settings.get(key, [])):
                        return False
                return True

            def can_track_light(frame, face):
                sample_position = stable_frames + frame - last_identity_frame
                return (previous_single is not None and sample_position >= 2 and
                        sample_position % 8 != 0 and
                        face.get('alignment_quality', {}).get('ok', True) and
                        overlap(previous_single, face['face_rect']) >= .65)

            def confirm_light(frame, image, face):
                if not face.get('alignment_quality', {}).get('ok', True):
                    return None
                try:
                    crop = _identity_crop(image, np.asarray(face['landmarks'], np.float32))
                    vector = first_pass_embedding(crop)
                    decision = identify(vector, people, threshold)
                except Exception:
                    # Full detection can still record this frame and report a failed embedding.
                    return None
                if (decision['status'] == 'matched' and face.get('_correction') == 'light_tracking'
                        and abs(decision['score'] - (threshold + .1)) <= .04):
                    # Small tracking shifts near the reference gate can change
                    # the reference set for every frame in the clip.
                    return None
                face['_light_embedding'] = (crop, vector)
                if decision['status'] == 'matched':
                    return decision['person_id']
                return None

            def decode_frames():
                nonlocal sampled_done
                for frame in range(start, end + 1):
                    check(stop)
                    if stride > 1 and frame % stride:
                        cap.grab()
                        continue
                    ok, image = cap.read()
                    if stride > 1:
                        sampled_done += 1
                        diag.update_job(jid, total=sampled_total)
                    if not ok and frame == end:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
                        ok, image = cap.read()
                    yield frame, image if ok else None

            def full_frames(frames):
                last_small = None
                for frame, image in frames:
                    cut = False
                    if image is not None and prepared and stride == 1:
                        small = cv2.resize(image, (32, 32)).astype(np.float32) / 255
                        cut = last_small is not None and float(np.mean(np.abs(small - last_small))) > .28
                        last_small = small
                    yield frame, image, cut, None

            frames = decode_frames()
            if light:
                from .light_analysis import analyze_frames, shot_frames
                frames = analyze_frames(shot_frames(frames, settings.get('shot_method', 'current')),
                                        detect_frame, confirm_light, light_eligible, face_type, stats,
                                        max_tracked=5 if sparse_identity else 2,
                                        can_track=can_track_light if sparse_identity else None)
                if prepared and people:
                    from .identity_continuity import precompute_light_motion
                    motion_cache = MotionCache()
                    frames = precompute_light_motion(frames, motion_cache)
            else:
                frames = full_frames(frames)
            for frame, image, cut, observation in frames:
                check(stop)
                if cut:
                    shots.append(frame)
                if image is None:
                    previous_single = None
                    stable_frames = 0
                    if frame >= end:
                        save_frame_record(frame, dict(status='original', raw_detections=0, valid_alignments=0,
                            faces=[], error='尾帧不可解码（容器元数据虚报帧数），自动按原画处理'))
                    else:
                        save_frame_record(frame, dict(status='processing_failed', raw_detections=0, valid_alignments=0,
                            faces=[], error='读取源帧失败'))
                    continue
                protected = prepared and any(r['start'] <= frame <= r['end'] for r in settings.get('original_ranges', []))
                detected_at = time.perf_counter()
                faces, evidence = observation if observation is not None else detect_frame(frame, image)
                _t_detect = time.perf_counter() - detected_at
                _t_mark = time.time()
                _t_write = 0.0
                if prepared and str(frame) in corrections:
                    from .alignment_corrections import apply as apply_alignment
                    correction_rows=[]
                    for row in corrections[str(frame)]:
                        pos=next((i for i,f in enumerate(faces) if f.get('_face_idx',i)==row.get('face_idx',0)),None)
                        if pos is not None: correction_rows.append(dict(row,face_idx=pos))
                        elif not faces: correction_rows.append(dict(row,face_idx=0))
                    faces=apply_alignment(faces,correction_rows,settings.get('config',{}).get('face_type','whole_face'))
                faces = repair_store.overlay(video,frame,faces,state=repair_state)
                if prepared: conn.execute('DELETE FROM face_data WHERE frame_idx=?',(frame,))
                if faces and evidence['status'] == 'not_detected':
                    evidence.update(status='matched',valid_alignments=len(faces),evidence_source='manual_repair')
                results = []
                person_mode = mode_at(segments, frame)
                current_threshold=threshold_for_frame(frame,threshold,settings.get('identity_threshold_ranges',[]))
                sample_identity = True
                if sparse_identity and len(faces) == 1 and evidence.get('raw_detections') == 1 and faces[0].get('alignment_quality', {}).get('ok', True):
                    rect = faces[0]['face_rect']
                    if previous_single is not None and (not shots or shots[-1] != frame) and overlap(previous_single, rect) >= .65:
                        stable_frames += 1
                    else:
                        stable_frames = 0
                    previous_single = rect
                    sample_identity = stable_frames < 2 or stable_frames % 8 == 0
                else:
                    previous_single = None
                    stable_frames = 0
                last_identity_frame = frame
                for fi, face in enumerate(faces):
                    fi=face.get('_face_idx',fi)
                    vector=None
                    valid = face.get('alignment_quality',{}).get('ok',True)
                    points = np.asarray(face['landmarks'],np.float32)
                    info = dict(face_idx=fi,landmarks=points.tolist(),face_rect=list(face['face_rect']),
                                alignment_quality=face.get('alignment_quality',{}),status='alignment_failed',
                                model='',person_id='',assignment_source='reference')
                    if evidence.get('evidence_source') == 'light_tracking':
                        info['geometry_source'] = 'light_tracking'
                    if valid:
                        override = face.get('identity_override')
                        from .sequence_identity import excluded
                        if prepared and excluded(frame,face['face_rect'],settings.get('identity_exclusions',{})):
                            info.update(status='manual_ignored',assignment_source='sequence_ignore')
                        elif override:
                            info.update(status='matched',model=override['model_id'],person_id=override['person_id'],assignment_source='manual')
                        elif person_mode == 'single' and (len(faces) != 1 or evidence.get('raw_detections', 1) not in (None, 1)):
                            info.update(status='identity_ambiguous',assignment_source='segment_single')
                        elif person_mode == 'single' and settings.get('default_model'):
                            info.update(status='matched',model=settings['default_model'],assignment_source='segment_single')
                        elif person_mode is None and settings.get('scope') == 'all' and settings.get('default_model'):
                            info.update(status='matched',model=settings['default_model'],assignment_source='all_faces')
                        elif people and not sample_identity:
                            info.update(status='identity_unmatched', assignment_source='track_pending',
                                        deferred_embedding=True)
                        elif people:
                            try:
                                cached = face.get('_light_embedding')
                                if cached is None:
                                    crop = _identity_crop(image, points)
                                    vector = first_pass_embedding(crop)
                                else:
                                    crop, vector = cached
                                info.update(identify(vector,people,current_threshold))
                            except Exception as error:
                                info.update(status='processing_failed',error=f'{type(error).__name__}: {error}')
                        else:
                            info.update(status='identity_unmatched')
                        if not people and not override:
                            # 片段自己当参考：先留特征，循环结束后聚类定主要人物。
                            # crop 必须绑定：prepared 模式下 identity_vectors 的质量分也要用它。
                            try:
                                crop=_identity_crop(image,points)
                                vector=compute_embedding(crop)
                                if np.isfinite(vector).all() and np.linalg.norm(vector)>0:
                                    staged[(frame,fi)]=vector/np.linalg.norm(vector)
                            except Exception:
                                vector=None
                                crop=None
                        conn.execute('INSERT OR REPLACE INTO face_data VALUES(?,?,?,?,?,?,?,?)',
                            (frame,fi,json.dumps(info['face_rect']),json.dumps(info['landmarks']),
                             json.dumps(np.asarray(face['transform_mat']).tolist()),256,info['model'],info['person_id']))
                        conn.execute('INSERT OR REPLACE INTO identity_evidence VALUES(?,?,?)',(frame,fi,json.dumps(info)))
                        if prepared and vector is not None:
                            quality=float(cv2.Laplacian(cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var())
                            conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',(frame,fi,json.dumps(vector.tolist()),quality))
                    results.append(info)
                conn.commit()
                save_frame_record(frame,dict(evidence,faces=results,status='original' if protected else diag.frame_status(evidence,results)))
                _prof = dict(write=round(_t_write,3), detect=round(_t_detect,3),
                             rest=round(time.time()-_t_mark,3))
                if (frame-start)%10==0 or frame==end:
                    # 统一进度尺度：analysis 占 0-70%，之后还有 references/repair 两个阶段，
                    # 否则进度条到 100% 而任务未结束，前端会误报"已完成"。
                    _raw=sampled_done if stride>1 else frame-start+1
                    diag.update_job(jid,done=_raw,total=(sampled_total if stride>1 else end-start+1),
                                    progress=round(_raw/max(1,(sampled_total if stride>1 else end-start+1))*70,1),profile=_prof)
            if pending_records:
                diag.save_records(jid, pending_records)
                pending_records.clear()
            first_pass_embedding = compute_embedding
            diag.update_job(jid, analysis_stats=dict(stats))
            person=auto_person(staged) if staged else None
            # 全部人脸模式不做身份判定，但照样聚类，用来提示“这段出现了别的长相”。
            judge=bool(person) and settings.get('scope')!='all'
            if person:
                model=settings.get('default_model','')
                applied=apply_auto(conn,staged,person,model) if judge else 0
                centroid=np.asarray(person['embedding'],np.float32)
                others=sum(1 for vector in staged.values() if float(vector @ centroid)<person['match'])
                diag.update_job(jid,auto_person=dict(person,model=model),
                                auto_summary=dict(size=person['size'],assigned=applied,model=model,
                                                  match=person['match'],scan=person['scan'],
                                                  cohesion=person['cohesion'],others=others))
                person=dict(person,model=model)
            if (people or judge) and not survey:
                if prepared and people:
                    diag.update_job(jid,phase='references',progress=72)
                    from .identity_plan import enrich
                    people,enrichment=enrich(conn,people,threshold,lambda:check(stop),settings.get('identity_threshold_ranges'))
                    diag.update_job(jid,auto_reference_count=enrichment['referenceCount'],auto_reference_sources=enrichment['sources'])
                embeddings, groups = {}, {}
                for pid, row in people.items():
                    groups[pid] = []
                    for n, vector in enumerate(row['references']):
                        key = pid+':'+str(n)
                        embeddings[key] = vector
                        groups[pid].append(key)
                if person and not people:
                    key='auto:0'
                    embeddings[key]=np.asarray(person['embedding'],np.float32)
                    groups['auto']=[key]
                # 没选参考人脸时，诊断已经从本段自动识别出主导人物；
                # 把它当作「单条参考」走 identify()，让每帧都有分数（否则 UI 拿不到数据）。
                # 用 identify() 而不直接点积，是为了和导出保持同一把尺子。
                # 参考张数按片段长度决定（短片段 1 张就够），并挑角度分散的那几张。
                # 一致性太低时不生成参考：那说明本段没有主导人物，硬算会误报满屏红。
                _cohesion = float((person or {}).get('cohesion') or 0.0)
                if person and not people and _cohesion >= 0.75:
                    from .identity_recall import pick_references, reference_count
                    _want = reference_count(end - start + 1)
                    _picked = pick_references(list(staged.values()), _want)
                    if not _picked:
                        _picked = [np.asarray(person['embedding'], np.float32)]
                    _auto_refs = {'auto': {'model': settings.get('default_model') or '',
                                           'references': [np.asarray(v, np.float32) for v in _picked]}}
                    _auto_thr = float(person.get('match', threshold))
                    for (_f, _fi), _vec in sorted(staged.items()):
                        _ev = identify(np.asarray(_vec, np.float32), _auto_refs, _auto_thr)
                        _ev.update(assignment_source='auto_reference', threshold=round(_auto_thr, 4))
                        conn.execute('INSERT OR REPLACE INTO identity_evidence VALUES(?,?,?)',
                                     (_f, _fi, json.dumps(_ev)))
                    conn.commit()
                elif person and not people:
                    diag.update_job(jid, auto_reference_skipped='cohesion %.2f < 0.75' % _cohesion)
                diag.update_job(jid,phase='repair',progress=78)
                try:
                    def _repair_progress(done=0,total=0):
                        check(stop)
                        if total:   # repair 占 78-100%：这是最后也最耗时的一段
                            diag.update_job(jid,progress=round(78+done/max(1,total)*22,1))
                    if prepared and people and motion_cache is None:
                        motion_cache = MotionCache()
                    if prepared and people:
                        from .identity_neighbours import recover_if_enabled
                        from .identity_tracks import apply_tracks, fill_deferred_embeddings, recover_geometry, report_progress
                        def _neighbour_progress(done, total):
                            check(stop)
                            diag.update_job(jid, phase='neighbours',
                                            progress=round(72 + 2 * done / max(1, total), 1))
                        stage_timings = {}
                        t0 = time.perf_counter()
                        neighbour_summary = recover_if_enabled(conn, index, people, settings, shots, lambda:check(stop),
                                                               progress=_neighbour_progress)
                        stage_timings['neighbours'] = round(time.perf_counter() - t0, 2)
                        t0 = time.perf_counter()
                        track_faces = apply_tracks(conn, index, people, shots, report_progress(jid, lambda:check(stop)),
                                                  motion_cache=motion_cache, prefetch=True)
                        stage_timings['tracks'] = round(time.perf_counter() - t0, 2)
                        if light and motion_cache is not None:
                            diag.update_job(jid, motion_cache=dict(hits=motion_cache.hits,
                                                                   misses=motion_cache.misses))
                        diag.update_job(jid, phase='fallback', progress=78)
                        t0 = time.perf_counter()
                        fallback_faces = fill_deferred_embeddings(conn, index, people, threshold,
                                                                  settings.get('identity_threshold_ranges', []),
                                                                  lambda:check(stop),
                                                                  embedding=embedding_cache.lookup if embedding_cache else None)
                        if embedding_cache:
                            diag.update_job(jid, embedding_cache=dict(hits=embedding_cache.hits,
                                                                       misses=embedding_cache.misses))
                            embedding_cache = None
                        stage_timings['fallback'] = round(time.perf_counter() - t0, 2)
                        diag.update_job(jid, phase='repair', progress=78)
                    else:
                        stage_timings = {}
                    # 阈值自动校准 + 二次判定：L1 锚点与各恢复源都落定之后，对仍未匹配的
                    # 脸用校准阈值再判一次（防漂移下限照旧）。放在 gaps 之前，二次判定
                    # 认出的脸可以作为短断恢复的边界锚。只跑在 identity_plan 分析上
                    # （其余诊断没有 identity_vectors 表）。
                    if prepared and people and original_refs:
                        calibrated = calibrated_second_pass(conn, original_refs, people, lambda: check(stop))
                        if calibrated:
                            diag.update_job(jid, **calibrated)
                    t0 = time.perf_counter()
                    recovery=recover_identity_gaps(database,index,embeddings,groups,_identity_crop,compute_embedding,
                                          fps=fps,threshold=(person['match'] if person and not people else threshold),
                                          progress=_repair_progress,segments=segments,shots=shots,
                                          threshold_ranges=settings.get('identity_threshold_ranges'), motion_cache=motion_cache)
                    stage_timings['gaps'] = round(time.perf_counter() - t0, 2)
                    motion_cache = None
                    if prepared and people:
                        recovery.update(neighbour_summary)
                        recovery['track_faces'] = track_faces
                        recovery['fallback_embeddings'] = fallback_faces
                        t0 = time.perf_counter()
                        recovery['geometry_faces'] = recover_geometry(conn, jid, index, people, settings,
                                                                     shots, fps, lambda:check(stop))
                        stage_timings['geometry'] = round(time.perf_counter() - t0, 2)
                        # 簇锚定二次判定：全部恢复源处理完之后的真残差按锚定簇整体
                        # 提线（紧锚口径，work/ceiling-lab/levers/簇锚定二次判定）。
                        t0 = time.perf_counter()
                        recovery['cluster_anchor_faces'] = cluster_anchor_pass(conn, people,
                                                                               original_refs, lambda: check(stop))
                        stage_timings['cluster_anchor'] = round(time.perf_counter() - t0, 2)
                    diag.update_job(jid, stage_timings=stage_timings)
                finally:
                    index.close()
                diag.update_job(jid,recovery=recovery,shots=shots)
                summary = merge_evidence_into_records(conn, stop, validate=validate_source)
                # 恢复期按需抽取的帧用完即删：立项目标是"不占硬盘"。
                # 之后的修复预案会再按需抽取（LazyFrames），不会丢失能力。
                shutil.rmtree(str(folder),ignore_errors=True)
            elif survey:
                # 导入即体检：分析结果保持"纯普查"（全部 identity_unmatched），
                # 派生结论留给绑定人物后的重放。这里只把候选身份交给 UI。
                diag.update_job(jid,shots=shots,auto_candidates=_collect_candidates(conn,staged))
        if summary is None:
            validate_source()
            summary = dict(Counter(r['status'] for r in diag.iter_records(jid)))
        diag.update_job(jid,status='complete',phase='complete',summary=summary,done=end-start+1,progress=100)
    finally:
        try:
            if frames is not None:
                close_frames = getattr(frames, 'close', None)
                if close_frames:
                    close_frames()
        finally:
            cap.release()


def plan_path(jid, pid):
    diag.job_path(pid)  # validate UUID syntax without creating a job
    return diag.job_path(jid)/('plan-'+pid+'.json')


def preview_state(jid, pid, video, source_frame):
    """把一份已完成的预案压成"只含这一帧"的内存态，供预览叠加（不落盘、不改 revision）。

    校验和服务端其它入口一致：预案完成、源视频指纹一致、修复版本一致、
    这一帧确实属于该诊断范围。预览只读这份合成出来的 state。
    """
    meta = diag.read_job(jid)
    if meta['status'] != 'complete':
        raise ValueError('请先完成诊断')
    if diag.source_identity(video) != meta['identity']:
        raise ValueError('源视频已改变，请重新诊断')
    current = repair_store.read(video)
    revision = current['revision']
    if meta.get('revision', 0) != revision:
        raise ValueError('项目修复版本已改变，请重新诊断')
    plan = json.loads(plan_path(jid, pid).read_text('utf8'))
    if plan.get('status') != 'complete':
        raise ValueError('预案还没有完成')
    if plan.get('identity') != meta['identity']:
        raise ValueError('源视频已改变，请重新检查')
    if plan.get('revision', revision) != revision:
        raise ValueError('预案已过期，请重新检查')
    if not (meta['start'] <= source_frame <= meta['end']):
        raise ValueError('这一帧不在预案的检查范围内')
    key = str(source_frame)
    rows = repair_store.merge_frame_rows(current['frames'].get(key, []), plan.get('updates', {}).get(key, []))
    return {'revision': revision, 'frames': {key: rows}, 'history': []}


def public_plan(plan):
    return {k:v for k,v in plan.items() if k not in ('updates',)}


def repair_preview(jid, request):
    meta = diag.read_job(jid)
    if meta['status'] != 'complete':
        raise ValueError('请先完成诊断')
    video = meta['identity'][0]
    if diag.source_identity(video) != meta['identity']:
        raise ValueError('源视频已改变')
    revision = repair_store.read(video)['revision']
    if meta.get('revision', 0) != revision:
        raise ValueError('项目修复版本已改变，请重新诊断')
    start, end = request.get('start',meta['start']), request.get('end',meta['end'])
    if start < meta['start'] or end > meta['end'] or end < start:
        raise ValueError('修复范围必须包含在已完成的诊断范围内')
    if request['operation'] not in ('redetect','continuity','assign','scan'):
        raise ValueError('未知修复操作')
    pid = uuid.uuid4().hex
    plan = dict(id=pid,job_id=jid,identity=meta['identity'],config_version=meta.get('config_version',''),revision=revision,
                status='running',operation=request['operation'],affected_frames=0,unresolved=[],updates={},error='')
    stop = threading.Event()
    with LOCK:
        if STOPS:
            raise ValueError('已有分析任务正在运行')
        diag.dump(plan_path(jid,pid),plan)
        STOPS[jid+':'+pid] = stop
    threading.Thread(target=_preview,args=(meta,plan,request,stop),daemon=True,name='merge-repair-preview').start()
    return public_plan(plan)


def _preview(meta, plan, request, stop):
    from .identity_continuity import motion_agrees, to_gray
    jid = meta['id']
    # 诊断帧不再批量落盘：修复预案用到的帧按需从源视频抽取（读穿缓存）。
    frames = LazyFrames(meta['identity'][0], diag.job_path(jid)/'frames', lambda: check(stop))
    child = None
    try:
        check(stop)
        rows = diag.records(jid,request.get('start',meta['start']),request.get('end',meta['end']))
        if not rows:
            raise ValueError('选定范围没有诊断数据')
        operation = request['operation']
        if operation == 'redetect':
            from .detector.factory import DetectorFactory, LandmarkFactory
            from .detector.pipeline import align_from_rect
            from xlib.onnxruntime import get_cpu_device_info
            device = get_cpu_device_info(); device._intra_threads = 2
            landmarker = LandmarkFactory.create(request.get('landmarker') or meta['settings'].get('landmarker','insightface-2d106det'),device)
            detector = None
            for record in rows:
                check(stop)
                status = record.get('detection_status',record['status'])
                if status not in ('not_detected','alignment_failed'):
                    if record['status'] not in ('matched','composited','original','original_person'):
                        plan['unresolved'].append({'frame':record['frame_idx'],'reason':'已有检测框，请使用身份修复；不重复检测'})
                    continue
                image = frames.read(record['frame_idx'])
                if image is None:
                    plan['unresolved'].append({'frame':record['frame_idx'],'reason':'无法从源视频读取该帧（素材可能已移动）'})
                    continue
                if status == 'alignment_failed':
                    # Keep the known box: adjust crops/padding before changing
                    # the selected landmark algorithm. Never infer "no face".
                    faces = [candidate for f in record['faces']
                             for candidate in align_from_rect(landmarker,image,f['face_rect'],margin=.15)]
                else:
                    if detector is None:
                        detector = DetectorFactory.create('RetinaFace_10g',device)
                    faces, _ = diag.detect_evidence(detector,landmarker,image,margin=.4)
                updates = [dict(kind='redetect',landmarks=np.asarray(f['landmarks']).tolist(),face_rect=list(f['face_rect']),
                                anchor=f"{record['frame_idx']}:{fi}") for fi,f in enumerate(faces)
                           if f.get('alignment_quality',{}).get('ok',True)]
                if updates:
                    plan['updates'][str(record['frame_idx'])] = updates
                else:
                    plan['unresolved'].append({'frame':record['frame_idx'],'reason':'重新标点仍不可靠' if status=='alignment_failed' else '备用检测器仍未取得可靠人脸'})
        elif operation == 'continuity':
            for record in rows:
                check(stop)
                updates = [dict(kind='identity',landmarks=f['landmarks'],face_rect=f['face_rect'],
                    anchor='continuity:'+str(record['frame_idx']),person_id=f['person_id'],model_id=f['model'])
                    for f in record['faces'] if f.get('assignment_source')=='continuity']
                if updates:
                    plan['updates'][str(record['frame_idx'])] = updates
                elif record['status'] not in ('matched','composited','original','original_person'):
                    plan['unresolved'].append({'frame':record['frame_idx'],'reason':record['status']})
        elif operation == 'assign':
            anchor = request['anchor_frame']
            candidates = [r for r in rows if r['frame_idx']==anchor]
            face = next((f for r in candidates for f in r['faces'] if f['face_idx']==request['face_idx']),None)
            if face is None or not request.get('person_id') or not request.get('model_id'):
                raise ValueError('请选中具体人脸、人物和模型')
            from .identity_policy import profiles
            people = profiles(meta['settings'].get('face_db',{}),meta['settings'].get('face_model_map',{}),diag.source_key(meta['identity'][0]))
            if request['person_id'] not in people or people[request['person_id']]['model'] != request['model_id']:
                raise ValueError('人物与模型绑定已改变，请重新诊断')
            by_frame = {r['frame_idx']:r for r in rows}
            def accept(idx, f):
                plan['updates'][str(idx)] = [dict(kind='identity',landmarks=f['landmarks'],face_rect=f['face_rect'],
                    person_id=request['person_id'],model_id=request['model_id'],anchor=f'{anchor}:{request["face_idx"]}')]
            accept(anchor,face)
            for direction in (-1,1):
                previous, prev_idx = face, anchor
                for idx in range(anchor+direction,rows[-1]['frame_idx']+1 if direction>0 else rows[0]['frame_idx']-1,direction):
                    check(stop)
                    record = by_frame.get(idx)
                    a = frames.read(prev_idx)
                    b = frames.read(idx)
                    match = None
                    if record and a is not None and b is not None:
                        ga, sa = to_gray(a); gb, sb = to_gray(b)
                        matches = [f for f in record['faces'] if f.get('alignment_quality',{}).get('ok',True)
                                   and (not f.get('person_id') or f['person_id']==request['person_id'])
                                   and motion_agrees(ga,gb,np.asarray(previous['landmarks'],np.float32)*sa,
                                                     np.asarray(f['landmarks'],np.float32)*sb)]
                        if len(matches)==1:
                            match = matches[0]
                    if match is None:
                        plan['unresolved'].extend({'frame':f,'reason':'无法可靠对应所选人脸'}
                            for f in range(idx,rows[-1]['frame_idx']+1 if direction>0 else rows[0]['frame_idx']-1,direction))
                        break
                    accept(idx,match)
                    previous,prev_idx = match,idx
        elif operation == 'scan':
            from .export_pipeline import _identity_crop
            from .face_embedder import compute_embedding
            from .identity_continuity import motion_agrees, to_gray
            from .identity_policy import profiles
            video = meta['identity'][0]
            people=profiles(meta['settings'].get('face_db',{}),meta['settings'].get('face_model_map',{}),
                            diag.source_key(video))
            person=scan_person(meta,people)
            if not person:
                raise ValueError('这段没有可用于核对的参考，请先诊断')
            if not person['model']:
                raise ValueError('请先选择换脸模型，再核对漏判')
            centroid=np.asarray(person['embedding'],np.float32)
            confirmed={}
            for record in rows:
                if record['status'] in ('matched','composited'):
                    for f in record['faces']:
                        if f.get('person_id')==person['person_id'] and f.get('model'):
                            confirmed[record['frame_idx']]=f
                            break
            for record in rows:
                check(stop)
                frame=record['frame_idx']
                if record['status'] in ('matched','composited','original','original_person'):
                    continue
                faces=[f for f in record['faces'] if f.get('alignment_quality',{}).get('ok',True)]
                if len(faces)!=1:
                    plan['unresolved'].append({'frame':frame,'reason':'画面里不止一张脸，不自动捞回'})
                    continue
                face=faces[0]
                image=frames.read(frame)
                if image is None:
                    plan['unresolved'].append({'frame':frame,'reason':'无法从源视频读取该帧（素材可能已移动）'})
                    continue
                try:
                    score=float(compute_embedding(_identity_crop(image,np.asarray(face['landmarks'],np.float32))) @ centroid)
                except Exception as error:
                    plan['unresolved'].append({'frame':frame,'reason':f'{type(error).__name__}: {error}'})
                    continue
                if score < person['scan']:
                    plan['unresolved'].append({'frame':frame,'reason':'分数仍低于自动捞回线'})
                    continue
                linked=False
                for delta in (-1,1,-2,2,-3,3):
                    other=confirmed.get(frame+delta)
                    if not other:
                        continue
                    a=frames.read(frame+delta)
                    if a is None:
                        continue
                    ga,sa=to_gray(a); gb,sb=to_gray(image)
                    pa=np.asarray(other['landmarks'],np.float32)*sa
                    pb=np.asarray(face['landmarks'],np.float32)*sb
                    if motion_agrees(ga,gb,pa,pb) and motion_agrees(gb,ga,pb,pa):
                        linked=True
                        break
                if not linked:
                    plan['unresolved'].append({'frame':frame,'reason':'附近没有能对上的已确认帧'})
                    continue
                plan['updates'][str(frame)]=[dict(kind='identity',landmarks=face['landmarks'],
                    face_rect=face['face_rect'],person_id=person['person_id'],model_id=person['model'],
                    anchor='scan:'+str(frame))]
        else:
            raise ValueError('未知修复操作')
        check(stop)
        people = sorted({u['person_id'] for updates in plan['updates'].values() for u in updates if u.get('person_id')})
        models = sorted({u['model_id'] for updates in plan['updates'].values() for u in updates if u.get('model_id')})
        plan.update(status='complete',affected_frames=len(plan['updates']),people=people,models=models)
    except Cancelled:
        plan.update(status='cancelled',updates={})
    except Exception as error:
        plan.update(status='error',error=str(error),updates={})
    finally:
        if child and plan['status'] in ('error','cancelled'):
            diag.update_job(child['id'],status=plan['status'],error=plan.get('error',''))
        diag.dump(plan_path(jid,plan['id']),plan)
        frames.close()
        # 预览按需抽取的帧用完即删；应用修复走 repair_store，不需要帧。
        shutil.rmtree(str(diag.job_path(jid)/'frames'),ignore_errors=True)
        stop.set()
        with LOCK:
            STOPS.pop(jid+':'+plan['id'],None)
