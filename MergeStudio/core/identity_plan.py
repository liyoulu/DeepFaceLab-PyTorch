"""Source-frame identity decisions shared verbatim by preview and ordered export.

Only completed, version-matched analyses can supply geometry or identity. Clip
order and local target exclusions are applied when consuming the source plan.
"""
import hashlib
import json
import sqlite3
import threading
from contextlib import closing, ExitStack
from pathlib import Path

import cv2
import numpy as np

from . import merge_diagnostics as diag, repair_store
from .identity_policy import DRIFT_FLOOR, identify, identify_with_floor, profiles
from .identity_signatures import digest, file_version

_PRESERVED_SOURCES = {'manual', 'sequence_ignore'}
_DERIVED_SOURCES = {'continuity', 'auto_reference', 'segment_single', 'all_faces',
                    'track', 'track_sampled', 'geometry_recovery', 'neighbour_reference',
                    'cluster_anchor'}

VERSION = 'source-identity-1'
NORMAL = {'matched', 'original', 'original_person', 'manual_ignored'}
# 自动补回的判定来源（人工 manual 与片段模式 segment_single/all_faces 不算补回）。
# 「已修复 N 处」与 recoveredBySource 按这里计数，缺一种来源就少报。
_AUTO_RECOVERY_SOURCES = ('continuity', 'auto_reference', 'track', 'track_sampled',
                          'geometry_recovery', 'neighbour_reference', 'cluster_anchor')


def geometry_override_error(document,asset):
    """片段级检测/对齐参数覆盖：这份分析是按项目参数做的，不能拿来复用。"""
    config=document.get('config',{})
    geometry_defaults={'face_margin':.4,'face_type':'whole_face','detect_mode':'always'}
    for clip in document.get('clips',[]):
        if clip['assetId']!=asset['id'] or clip.get('mode')=='original': continue
        if any(key in clip.get('config',{}) and clip['config'][key]!=config.get(key,default)
               for key,default in geometry_defaults.items()):
            return '片段覆盖了检测或对齐参数，请恢复项目参数或停用自动恢复'
    return ''


def policy_for(document,asset,references,mapping):
    """消费期判定所需的策略输入：参考、模型映射、阈值、局部阈值、签名。

    references/mapping 由 compile_plan 按片段算好（已应用该片段的 targetPersonIds），
    所以"这一段只换 A"这件事仍然生效，而判定用的是项目级策略签名。
    """
    from . import identity_signatures
    ranges=asset.get('identityThresholdRanges',
                     document.get('identityThresholdRanges',[]) if len(document.get('assets') or [])==1 else [])
    return dict(face_db=references,face_model_map=mapping,
                threshold=document.get('identityThreshold',.5),threshold_ranges=ranges,
                signature=identity_signatures.policy(document,asset),
                reference_signature=identity_signatures.reference_policy(document,asset))



def settings_for(document,asset,survey=False, full_survey=False):
    from . import alignment_corrections
    from . import identity_signatures
    if document.get('identityScope','selected')!='selected':
        raise ValueError('请先确认项目人物处理，再自动分析；旧的全部人脸设置不会被自动更改')
    refs,mapping={},{}
    space=None    # 文档参考是旧空间特征；进 face_db 前一律重提到当前特征空间（带缓存）
    for person in document['people']:
        for i,ref in enumerate(person.get('references',[])):
            if ref.get('embedding'):
                key=person['id']+':'+str(i)
                if space is None:
                    from .reference_vectors import document_reference_vectors
                    space=document_reference_vectors(document)
                refs[key]=dict(person_id=person['id'],embedding=[float(v) for v in space[key]])
                mapping[key]=person.get('model','')
    if not survey and (not refs or not any(mapping.values())):
        raise ValueError('请先确认要替换的人物、有效参考和模型')
    profiles(refs,mapping)
    config=document.get('config',{})
    override=geometry_override_error(document,asset)
    if override: raise ValueError(override)
    # DFL source landmarks are handled explicitly, never replaced by guessed boxes.
    dfl=Path(asset['path']).parent/Path(asset['path']).stem/'aligned'
    aligned=[file_version(p) for p in sorted(dfl.glob('*.jpg'))] if config.get('detect_mode')=='skip_dfl' else []
    exclusions={}
    for track in (asset.get('analysis') or {}).get('tracks',[]):
        if asset.get('assignments',{}).get(track['id'])=='ignore':
            for observation in track.get('observations',[]):
                exclusions.setdefault(str(observation['frame']),[]).append(observation['rect'])
    repairs=repair_store.read(asset['path'])
    repair_models={row.get('model_id') for rows in repairs['frames'].values() for row in rows}
    settings=dict(purpose='identity_plan',plan_version=VERSION,video_path=str(Path(asset['path']).resolve()),
        start=0,end=asset['totalFrames']-1,scope='selected',face_db=refs,face_model_map=mapping,        detector=document.get('detector','TinyMog'),landmarker=document.get('landmarker','insightface-2d106det'),
        identity_threshold=document.get('identityThreshold',.5),
        config={key:config[key] for key in ('face_margin','face_type','detect_mode') if key in config},
        original_ranges=asset.get('originalRanges',[]),identity_exclusions=exclusions,
        angle_segments=asset.get('angleSegments',document.get('angleSegments',[]) if len(document['assets'])==1 else []),identity_threshold_ranges=asset.get('identityThresholdRanges',document.get('identityThresholdRanges',[]) if len(document['assets'])==1 else []),cut_segments=[],
        alignment=digest(alignment_corrections.read(asset['path'])),
        aligned_versions=digest(aligned),
        # 分析层只看"检测+特征"的输入；参考、阈值、人工决定、DFM 都不在这里。
        model_versions=identity_signatures.detector_versions(document,repair_models),source=diag.source_identity(asset['path']))
    if survey:
        from .project_document import rate
        settings['survey']=True
        # 找候选人只需要抽样。正式判定仍使用全密度证据。
        stride=max(1,round(rate(asset['fps'])))
        if full_survey:
            settings['full_survey'] = True
        elif stride>1:
            settings['survey_stride'] = stride
    settings['analysis_signature']=identity_signatures.analysis(
        document,asset,versions=settings['model_versions'])
    settings['policy_signature']=identity_signatures.policy(document,asset)
    from .identity_neighbours import TRIAL_ENABLED, TRIAL_POLICY
    if TRIAL_ENABLED:
        settings['neighbour_policy'] = TRIAL_POLICY
    settings['reference_signature']=identity_signatures.reference_policy(document,asset)
    settings['composition_signature']=identity_signatures.composition(document,asset,dfm_versions=identity_signatures.dfm_versions(document,repair_models))
    return settings


def start(document,path,survey=False, full_survey=False, analysis_mode='full', shot_method='scdet'):
    from . import project_document as projects, analysis_jobs
    clean=json.loads(json.dumps(document))
    for a in clean['assets']: a.pop('identityPlan',None)
    asset=next((a for a in clean['assets'] if Path(a['path']).resolve()==Path(path).resolve()),None)
    if asset is None: raise ValueError('素材不属于当前项目')
    if not survey:
        if any(c.get('legacyPersonMode')=='single' for c in clean['clips'] if c['assetId']==asset['id']):
            raise ValueError('此素材仍有旧单人片段设置，请先明确恢复项目人物设置')
        projects.compile_plan(clean)
    settings=settings_for(clean,asset,survey=survey,full_survey=full_survey)
    if analysis_mode not in ('full', 'light') or shot_method not in ('current', 'scdet', 'adaptive'):
        raise ValueError('未知的分析模式或镜头检测方式')
    light = analysis_mode == 'light' and not survey
    if light:
        settings.update(analysis_mode='light', shot_method=shot_method)
    # 索引只按分析层去重：改参考/阈值/DFM 不该逼出一次全新的分析。
    settings['identity_signature']=settings['analysis_signature']
    index_key = settings['analysis_signature']
    if light:
        index_key = digest([index_key, 'light-v4', shot_method])
    index=diag.ROOT/'identity-index'/(index_key+'.json')
    with analysis_jobs.LOCK:
        def _matches(meta):
            return (meta['settings'].get('policy_signature')==settings['policy_signature']
                    and bool(meta['settings'].get('survey'))==survey
                    and bool(meta['settings'].get('full_survey')) == settings.get('full_survey', False))
        previous=None;meta=None
        try: previous=json.loads(index.read_text('utf8'))['jobId']
        except (OSError,ValueError,KeyError): previous=None
        if previous:
            try: meta=diag.read_job(previous)
            except (OSError,ValueError,KeyError): meta=None
        if meta and meta['status']=='running' and previous in analysis_jobs.STOPS:
            if _matches(meta): return analysis_jobs.public_job(meta)
            if not survey and bool(meta['settings'].get('survey')) and not meta['settings'].get('survey_stride'):
                # 导入体检正在跑，而用户已绑好人物：排队一次重放，体检一完成
                # 就按当前人物出正式结论（analysis_jobs._run 里衔接）。
                diag.update_job(previous,replay_to=settings)
                return analysis_jobs.public_job(diag.read_job(previous))
            analysis_jobs.cancel(previous)
            raise ValueError('旧的自动处理正在取消，请稍后重试')
        if meta and meta['status']=='complete':
            if _matches(meta): return result(previous, video=asset['path'])
            if not light and not survey and not meta['settings'].get('survey_stride'):
                # 分析层相同、判定层不同：用已存特征重放（L1/L2），不重新检测。
                # 抽样体检（survey_stride>1）特征不全，不能作重放基座——走全新全密度扫描。
                return _start_replay(previous, settings, index, video=asset['path'])
        asset_hash = diag.content_hash(asset['path'])
        asset_path = diag.source_identity(asset['path'])[0]
        for job_id in list(analysis_jobs.STOPS):
            if ':' in job_id: continue
            meta=diag.read_job(job_id)
            if meta.get('settings',{}).get('purpose')=='identity_plan' and (
                meta.get('content_hash')==asset_hash or meta['identity'][0]==asset_path
            ):
                analysis_jobs.cancel(job_id)
                raise ValueError('旧的自动处理正在取消，请稍后重试')
        job=analysis_jobs.start(asset['path'],settings)
        diag.dump(index,dict(jobId=job['id']))
        return job


def _replay(job_id,settings,stop):
    """L1/L2 重放：不重新检测，用已存 identity_vectors 按当前人物/阈值重出结论。

    步骤：作废旧派生行（人工行保留）→ L1 逐脸重判（纯 numpy）→ 参考扩展 →
    L2 闪断恢复（帧图按需补抽）→ 结论合并回 records → 替换 job 口径与签名。
    """
    from . import analysis_jobs
    from .identity_continuity import MotionCache, recover_identity_gaps
    from .identity_clusters import cluster_anchor_pass
    from .identity_neighbours import recover_if_enabled
    from .identity_tracks import (apply_tracks, fill_deferred_embeddings, reapply_saved_tracks,
                                  recover_geometry, report_progress)
    from .export_pipeline import _identity_crop, threshold_for_frame
    from .face_embedder import compute_embedding
    def check():
        analysis_jobs.check(stop)
    check()
    meta=diag.read_job(job_id)
    video=meta['identity'][0]

    def validate_source():
        if not diag.matches_source(meta, video):
            raise ValueError('源素材已改变，请重新分析')

    validate_source()
    people=profiles(settings.get('face_db',{}),settings.get('face_model_map',{}))
    # 用户原始参考（扩充前）留一份：阈值校准锚点与防漂移下限都以它为准。
    original_refs = {pid: np.asarray(row['references'], np.float32) for pid, row in people.items()}
    threshold=settings.get('identity_threshold',.5)
    ranges=settings.get('identity_threshold_ranges',[])
    database=diag.job_path(job_id)/'analysis.sqlite'
    with closing(sqlite3.connect(database)) as conn:
        diag.ensure_vectors_index(conn)
        has_saved_tracks = bool(conn.execute(
            "SELECT 1 FROM identity_evidence WHERE json_extract(payload, '$.track_id') IS NOT NULL LIMIT 1"
        ).fetchone())
        fast_vector_replay = bool(people) and has_saved_tracks and not settings.get('full_replay')
        # 一次性把所有特征向量读入内存：既避免无类型亲和导致的 LEFT JOIN 全表扫描，也让 L1 重判走批量写。
        vector_rows = conn.execute(
            'SELECT frame_idx, face_idx, embedding FROM identity_vectors ORDER BY frame_idx, face_idx'
        ).fetchall()
        vector_keys = {(f, fi) for f, fi, _ in vector_rows}
        # Reset prior inferred assignments. Manual choices and sequence exclusions survive.
        evidence_map = {}
        ev_updates = []
        face_resets = []
        drop_keys = ('model','person_id','score','margin','candidates','continuity_score','anchors','threshold',
                     'track_anchor_count','neighbour_anchors','cluster_anchors','error','floor_blocked','calibrated')
        if not fast_vector_replay:
            drop_keys = drop_keys + ('track_id',)
        for index,(frame,face_idx,payload) in enumerate(conn.execute('SELECT frame_idx,face_idx,payload FROM identity_evidence').fetchall()):
            if index%2000==0:
                check()
            ev=json.loads(payload)
            src = ev.get('assignment_source')
            if src in _PRESERVED_SOURCES or (ev.get('status') in (
                    'alignment_failed', 'processing_failed', 'manual_ignored')
                    and not (ev.get('deferred_embedding') and (frame, face_idx) not in vector_keys)):
                evidence_map[(frame, face_idx)] = ev
                continue
            is_deferred = (frame, face_idx) not in vector_keys and (
                ev.get('deferred_embedding') or src in ('track_pending', 'track_sampled'))
            source = 'track_pending' if is_deferred else 'reference'
            ev.update(status='identity_unmatched', assignment_source=source)
            for key in drop_keys:
                ev.pop(key,None)
            evidence_map[(frame, face_idx)] = ev
            ev_updates.append((json.dumps(ev), frame, face_idx))
            face_resets.append((frame, face_idx))
        with conn:
            if face_resets:
                conn.executemany("UPDATE face_data SET model='', face_id='' WHERE frame_idx=? AND face_idx=?", face_resets)
            if ev_updates:
                conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?', ev_updates)
        # 2) L1：当前策略重判每一张脸（内存字典 + executemany 批量回写）。
        l1_ev_updates, l1_face_updates = [], []
        total_vecs = max(1, len(vector_rows))
        for index,(frame,face_idx,encoded) in enumerate(vector_rows):
            if index%1000==0:
                check()
                diag.update_job(job_id,done=index,total=len(vector_rows),phase='replay',progress=70*index/total_vecs)
            ev=evidence_map.get((frame,face_idx))
            if ev is None:
                ev=dict()
            if ev.get('assignment_source') in _PRESERVED_SOURCES or ev.get('status') in (
                    'alignment_failed', 'processing_failed', 'manual_ignored'):
                continue
            local=threshold_for_frame(frame,threshold,ranges)
            hit=identify(np.asarray(json.loads(encoded),np.float32),people,local)
            source = 'geometry_recovery' if ev.get('geometry_recovered') else 'reference'
            ev.update(hit, assignment_source=source, threshold=round(local, 4))
            l1_ev_updates.append((json.dumps(ev), frame, face_idx))
            if hit.get('status')=='matched':
                l1_face_updates.append((hit.get('model',''),hit.get('person_id',''),frame,face_idx))
        with conn:
            if l1_ev_updates:
                conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?', l1_ev_updates)
            if l1_face_updates:
                conn.executemany('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?', l1_face_updates)
        # 3) 参考扩展：与正式分析同一把尺子（enrich 自己写回 auto_reference 行）。
        if people:
            diag.update_job(job_id,phase='references',progress=72)
            people,enrichment=enrich(conn,people,threshold,check,ranges)
            diag.update_job(job_id,auto_reference_count=enrichment['referenceCount'],
                            auto_reference_sources=enrichment['sources'])
        # 4) L2：闪断恢复。已有轨迹拓扑时走纯向量快速重放（不读视频、不算光流）；
        #    首次绑定（体检库无 track_id）或显式 full_replay 时走完整恢复。
        recovery=None
        if people and fast_vector_replay:
            from time import perf_counter as _clock
            stage_timings = {}
            diag.update_job(job_id, phase='tracks', progress=76)
            t0 = _clock()
            track_faces = reapply_saved_tracks(conn, people, check)
            stage_timings['tracks'] = round(_clock() - t0, 2)
            diag.update_job(job_id, phase='repair', progress=84)
            t0 = _clock()
            if original_refs:
                calibrated = calibrated_second_pass(conn, original_refs, people, check)
                if calibrated:
                    diag.update_job(job_id, **calibrated)
            stage_timings['calibrated'] = round(_clock() - t0, 2)
            t0 = _clock()
            cluster_faces = cluster_anchor_pass(conn, people, original_refs, check)
            stage_timings['cluster_anchor'] = round(_clock() - t0, 2)
            recovery = dict(candidate_gaps=0, recovered_faces=0, recovered_events=0, rejected={},
                            track_faces=track_faces, fallback_embeddings=0, geometry_faces=0,
                            cluster_anchor_faces=cluster_faces, fast_vector_replay=True)
            diag.update_job(job_id, stage_timings=stage_timings)
        elif people:
            shots = meta.get('shots', [])
            fps = meta.get('fps') or 30.
            embeddings,groups={},{}
            for pid,row in people.items():
                groups[pid]=[]
                for n,vector in enumerate(row['references']):
                    key=pid+':'+str(n);embeddings[key]=vector;groups[pid].append(key)
            motion_cache = MotionCache()
            frames=analysis_jobs.LazyFrames(video,diag.job_path(job_id)/'frames',check)
            def _replay_progress(done=0,total=0):
                check()   # 本地 check() 无参
                if total:   # 重放的 L2 恢复同样占 78-100%：与全量路径保持同一进度尺度
                    diag.update_job(job_id,progress=min(99,round(78+done/max(1,total)*21,1)))
            try:
                from time import perf_counter as _clock
                stage_timings = {}
                def _replay_neighbour_progress(done, total):
                    check()
                    diag.update_job(job_id, phase='neighbours',
                                    progress=round(72 + 2 * done / max(1, total), 1))
                t0 = _clock()
                neighbour_summary = recover_if_enabled(conn, frames, people, settings, shots, check,
                                                       progress=_replay_neighbour_progress)
                stage_timings['neighbours'] = round(_clock() - t0, 2)
                t0 = _clock()
                track_faces = apply_tracks(conn, frames, people, shots, report_progress(job_id, check),
                                           motion_cache=motion_cache)
                stage_timings['tracks'] = round(_clock() - t0, 2)
                diag.update_job(job_id, phase='fallback', progress=78)
                t0 = _clock()
                fallback_faces = fill_deferred_embeddings(conn, frames, people, threshold, ranges, check)
                stage_timings['fallback'] = round(_clock() - t0, 2)
                diag.update_job(job_id, phase='repair', progress=78)
                t0 = _clock()
                # 阈值自动校准 + 二次判定（与全量分析同一把尺子）：短断恢复之前，
                # 二次判定认出的脸可作为恢复的边界锚。
                if original_refs:
                    calibrated = calibrated_second_pass(conn, original_refs, people, check)
                    if calibrated:
                        diag.update_job(job_id, **calibrated)
                t0 = _clock()
                recovery=recover_identity_gaps(database,frames,embeddings,groups,_identity_crop,compute_embedding,
                                      fps=fps,threshold=threshold,progress=_replay_progress,
                                      segments=settings.get('cut_segments',[]),shots=shots,threshold_ranges=ranges,
                                      motion_cache=motion_cache)
                stage_timings['gaps'] = round(_clock() - t0, 2)
                motion_cache = None
                t0 = _clock()
                geometry_faces = recover_geometry(conn, job_id, frames, people, settings, shots, fps, check)
                stage_timings['geometry'] = round(_clock() - t0, 2)
                # 簇锚定二次判定（与全量分析同一步）：全部恢复源处理完的真残差按
                # 锚定簇整体提线（紧锚口径，work/ceiling-lab/levers/簇锚定二次判定）。
                t0 = _clock()
                cluster_faces = cluster_anchor_pass(conn, people, original_refs, check)
                stage_timings['cluster_anchor'] = round(_clock() - t0, 2)
                recovery.update(neighbour_summary, track_faces=track_faces, fallback_embeddings=fallback_faces,
                                geometry_faces=geometry_faces, cluster_anchor_faces=cluster_faces)
            finally:
                frames.close()
            diag.update_job(job_id, stage_timings=stage_timings)
        diag.update_job(job_id,phase='finalize',progress=99,recovery=recovery,shots=meta.get('shots',[]))
        # 5) 结论合并回 records；job 口径换成当前 settings（survey 标记清除）。
        summary = analysis_jobs.merge_evidence_into_records(conn, stop, reapply=True,
                                                            validate=validate_source)
        check()
    # 恢复期按需抽取的帧用完即删（修复预案会再按需抽取）。
    import shutil
    shutil.rmtree(str(diag.job_path(job_id)/'frames'),ignore_errors=True)
    settings.pop('survey',None)
    settings.pop('full_survey',None)
    diag.update_job(job_id,settings=settings,summary=summary,status='complete',phase='complete',progress=100,
                    done=len(vector_rows),total=len(vector_rows),replaying=False)


def _start_replay(previous, settings, index, video=None):
    from . import analysis_jobs
    old = diag.read_job(previous)
    target_video = video or old['identity'][0]
    job = diag.create_job(target_video, settings)
    job_id = job['id']
    meta = dict(old, id=job_id, created=job['created'], config_version=job['config_version'],
                identity=job['identity'], content_hash=job['content_hash'], content_identity=job['content_identity'],
                settings=settings, status='running', phase='replay', replaying=True,
                error='', done=0, total=0, progress=0)
    diag.dump(diag.job_path(job_id)/'job.json', meta)
    diag.dump(index, dict(jobId=job_id))
    stop = analysis_jobs.STOPS[job_id] = threading.Event()

    def run():
        failure = None
        try:
            source = (diag.job_path(previous)/'analysis.sqlite').resolve().as_uri() + '?mode=ro'
            target = diag.job_path(job_id)/'analysis.sqlite'
            with closing(sqlite3.connect(source, uri=True)) as source_db, closing(sqlite3.connect(target)) as target_db:
                source_db.backup(target_db, pages=256, progress=lambda *_: analysis_jobs.check(stop))
            _replay(job_id, settings, stop)
        except analysis_jobs.Cancelled:
            failure = dict(status='cancelled')
        except Exception as error:
            failure = dict(status='error', error=f'{type(error).__name__}: {error}')
        finally:
            with analysis_jobs.LOCK:
                try:
                    if failure:
                        diag.dump(index, dict(jobId=previous))
                        diag.update_job(job_id, **failure)
                finally:
                    stop.set()
                    analysis_jobs.STOPS.pop(job_id, None)

    threading.Thread(target=run, daemon=True, name='identity-replay').start()
    return analysis_jobs.public_job(meta)


def events(records,end=None,shots=None):
    """把逐帧异常压成"连续事件"，并带上面板需要的复核材料。

    每个事件除了区间，还给出：
    - `personIds`：这段里出现过的人物（人物卡要用它统计"这个人有几处问题"）；
    - `candidates`：可直接点选的候选框（谁被漏判、哪张是误检），面板据此按**框**处理，
      而不是按整帧——单人画面里同一帧可能真有一张脸外加一个误检框；
    - `actions`：允许对该事件做什么（保留原画 / 忽略选中框 / 确认选中框属于谁）。
    """
    out=[]
    for row in records:
        reason=row['status']
        if reason in NORMAL: continue
        frame=row['frame_idx']
        if out and out[-1]['reason']==reason and out[-1]['end']+1==frame and frame not in (shots or []):
            out[-1]['end']=frame;out[-1]['_rows'].append(row)
        else: out.append(dict(start=frame,end=frame,reason=reason,_rows=[row]))
    for event in out:
        rows=event.pop('_rows')
        event['id']=digest({key:event[key] for key in ('start','end','reason')})[:20]
        event['previewFrames']=[max(0,event['start']-1),(event['start']+event['end'])//2,min(end if end is not None else event['end']+1,event['end']+1)]
        persons,candidates=set(),[]
        for row in rows:
            for face in row.get('faces') or []:
                pid=face.get('person_id') or ''
                if pid: persons.add(pid)
                if len(candidates)>=12 or not face.get('face_rect'): continue
                candidates.append(dict(frame=row['frame_idx'],
                                       rect=[round(float(value),1) for value in face['face_rect']],
                                       status=face.get('status') or '',personId=pid,
                                       faceIdx=face.get('face_idx')))
        event['personIds']=sorted(persons)
        event['candidates']=candidates
        event['actions']=['original','ignore','confirm']
    return out


def _reference_hints(job_id, people, threshold, ranges, min_frames=30, floor=.35, limit=3):
    """同一长相成簇、对目标「够像却不达标」时，提示去补参考脸。

    只有对该人物相似度落在 [floor, 局部阈值) 的未匹配脸才进簇：更低的可能是别人、
    极端角度或坏对齐，提示它们只会添噪。簇内互相余弦 ≥ .55、帧数达到 min_frames
    才值得打扰用户；每簇给最多 5 张分散样张（frame+faceIdx，预览接口可直接取图）。
    注意：这不是让用户认可一组换脸决定——补参考之后每帧仍各自重判、各自过阈值。
    """
    from .export_pipeline import threshold_for_frame
    targets = {pid: row for pid, row in people.items() if row.get('model')}
    if not targets:
        return []
    refs = {pid: np.asarray(row['references'], np.float32) for pid, row in targets.items()}
    pools = {pid: [] for pid in targets}
    with closing(sqlite3.connect(diag.job_path(job_id) / 'analysis.sqlite')) as conn:
        diag.ensure_vectors_index(conn)
        rows = conn.execute("""
            SELECT v.frame_idx, v.face_idx, v.embedding, e.payload
            FROM identity_vectors v JOIN identity_evidence e USING (frame_idx, face_idx)
            WHERE json_extract(e.payload, '$.status') = 'identity_unmatched'
        """).fetchall()
    for frame, face, encoded, payload in rows:
        evidence = json.loads(payload)
        if evidence.get('assignment_source') not in (None, 'reference'):
            continue      # 已被自动补回/人工处理过的脸不再提示
        vector = np.asarray(json.loads(encoded), np.float32)
        norm = float(np.linalg.norm(vector))
        if not np.isfinite(vector).all() or norm <= 0:
            continue
        vector = vector / norm
        local = threshold_for_frame(frame, threshold, ranges)
        for pid, ref in refs.items():
            similarity = float((vector @ ref.T).max())
            if floor <= similarity < local:
                pools[pid].append((frame, face, vector))
                break
    hints = []
    for pid, pool in pools.items():
        clusters = []
        for row in sorted(pool, key=lambda row: row[0]):
            for cluster in clusters:
                if any(float(row[2] @ member[2]) >= .55 for member in cluster):
                    cluster.append(row)
                    break
            else:
                clusters.append([row])
        for cluster in clusters:
            count = len({row[0] for row in cluster})
            if count < min_frames:
                continue
            samples = []
            for frame, face, _vector in cluster:
                if any(abs(frame - seen) < min_frames for seen, _face in samples):
                    continue
                samples.append((frame, face))
                if len(samples) == 5:
                    break
            hints.append(dict(personId=pid, count=count, threshold=round(threshold, 4),
                              samples=[dict(frame=frame, faceIdx=face) for frame, face in samples]))
        if len(hints) >= limit:
            break
    hints.sort(key=lambda hint: -hint['count'])
    return hints[:limit]


def result(job_id, *, summary_only=False, video=None):
    meta=diag.read_job(job_id)
    if meta.get('settings',{}).get('purpose')!='identity_plan':
        raise ValueError('此任务不是自动人物处理')
    public={key:meta[key] for key in ('id','status','done','total','error','progress') if key in meta}
    public['phase']=meta.get('phase','analysis')
    public['analysisMode']=meta['settings'].get('analysis_mode', 'full')
    # 边跑边出：分析进行中先暴露**已完成区间**的问题事件，前端可立即上轨复核。
    # 后端逐帧落盘（analysis_jobs 每帧 save_record），这里按已落盘记录直接算，
    # 不等待整片完成；partial 标记让前端知道这是"进行中的部分结果"。
    if not summary_only and meta['status']=='running' and meta.get('done') and not meta.get('replaying'):
        settings=meta.get('settings',{})
        try:
            public.update(plan=dict(jobId=job_id,version=VERSION,partial=True,
                    signature=settings.get('analysis_signature') or settings.get('identity_signature'),
                    analysisSignature=settings.get('analysis_signature'),
                    policySignature=settings.get('policy_signature'),
                    compositionSignature=settings.get('composition_signature')),
                events=events(_partial_records(job_id,meta.get('end')),meta.get('end'),meta.get('shots',[])),
                recoveredFaces=0,recoveredEvents=0,autoReferences=0,autoCandidates=[],survey=bool(settings.get('survey')),
                partial=True)
        except Exception:
            pass   # 增量读取失败不影响主流程，等完成时给全量结果
    if meta['status']=='complete':
        check_video = video or meta['identity'][0]
        if not diag.matches_source(meta, check_video):raise ValueError('源素材已改变，自动处理结果失效')
        repaired=[];recovered_faces=0
        recovered_by_source=dict.fromkeys(_AUTO_RECOVERY_SOURCES,0)
        person_ranges = {}
        for record in diag.iter_records(job_id):
            for face in record.get('faces',[]):
                source=face.get('assignment_source')
                if source in recovered_by_source: recovered_by_source[source]+=1
            count=sum(f.get('assignment_source') in _AUTO_RECOVERY_SOURCES for f in record.get('faces',[]))
            frame = record['frame_idx']
            if count: repaired.append(frame);recovered_faces+=count
            for person in sorted({face['person_id'] for face in record.get('faces', ())
                                  if face.get('person_id') and face.get('status') in ('matched', 'original_person')}):
                ranges = person_ranges.setdefault(person, [])
                if ranges and ranges[-1]['end'] == frame - 1:
                    ranges[-1]['end'] = frame
                else:
                    ranges.append(dict(start=frame, end=frame))
        recovered_events=sum(i==0 or frame!=repaired[i-1]+1 for i,frame in enumerate(repaired))
        settings=meta.get('settings',{})
        try:
            _people=profiles(settings.get('face_db',{}),settings.get('face_model_map',{}))
            reference_hints=_reference_hints(job_id,_people,settings.get('identity_threshold',.5),
                                             settings.get('identity_threshold_ranges',[]))
        except (ValueError,KeyError,OSError,sqlite3.Error):
            reference_hints=[]
        public.update(plan=dict(jobId=job_id,version=VERSION,
                analysisMode=public['analysisMode'],
                signature=settings.get('analysis_signature') or settings.get('identity_signature'),
                analysisSignature=settings.get('analysis_signature'),
                policySignature=settings.get('policy_signature'),
                compositionSignature=settings.get('composition_signature')),
            events=events(diag.iter_records(job_id),meta['end'],meta.get('shots',[])),recoveredFaces=recovered_faces,
            recoveredEvents=recovered_events,recoveredBySource=recovered_by_source,
            referenceHints=reference_hints,
            autoReferences=meta.get('auto_reference_count',0),
            personRanges=person_ranges,fullSurvey=bool(settings.get('full_survey')),autoCandidates=meta.get('auto_candidates') or [],survey=bool(settings.get('survey')),
            calibratedThreshold=meta.get('calibrated_threshold'),
            calibratedPopulation=meta.get('calibrated_population',0),
            calibratedFaces=meta.get('calibrated_matched',0))
    return public


def validate(document,asset):
    """只校验**分析层**：参考/阈值/人工决定/DFM 变了不算失效。

    判定层的变化在消费期处理（`faces_at` 用当前策略重算），
    合成层的变化由导出/预览自己的合成参数决定。这样"确认一处人物"
    不会再要求重跑整片检测。
    """
    token=asset.get('identityPlan') or {}
    try:
        meta=diag.read_job(token['jobId'])
        settings=meta.get('settings',{})
        override=geometry_override_error(document,asset)
        if override: raise ValueError(override)
        from . import identity_signatures
        current=identity_signatures.detector_versions(document)
        signature=identity_signatures.analysis(document,asset,versions=current)
        stored=settings.get('analysis_signature') or settings.get('identity_signature')
        if meta['settings'].get('survey_stride'):
            raise ValueError('体检为抽样结果，绑定模型后请完成完整分析')
        if (meta['status']!='complete' or token.get('version')!=VERSION or stored!=signature or
                (token.get('analysisSignature') or token.get('signature'))!=signature):
            raise ValueError('素材、检测或对齐设置已改变，请重新自动分析')
        return dict(jobId=token['jobId'],version=VERSION,signature=signature,
                    analysisSignature=signature,
                    policySignature=token.get('policySignature') or settings.get('policy_signature'),
                    compositionSignature=token.get('compositionSignature') or settings.get('composition_signature'))
    except (KeyError,FileNotFoundError) as error:
        raise ValueError('自动身份处理缓存已失效，请重新分析') from error


_META_CACHE={}


def _job_meta(job_id):
    """job.json 在分析完成后不再变化；导出逐帧调用时不必每帧读一次文件。"""
    meta=_META_CACHE.get(job_id)
    if meta is None:
        meta=diag.read_job(job_id)
        if len(_META_CACHE)>32: _META_CACHE.clear()
        _META_CACHE[job_id]=meta
    return meta


def _apply_local_repairs(video, frame, faces, face_type, repair_state=None, corrections=None):
    """消费期局部叠加：把 alignment_corrections 与 repair_store 叠到单帧结果上。

    未修过的帧只做一次字典查找，零额外开销；预览与导出共用此函数，确保结论完全一致。
    """
    if not video:
        return faces
    key = str(frame)
    corr_rows = corrections.get(key, []) if corrections is not None else []
    rep_rows = repair_state['frames'].get(key, []) if repair_state is not None else []
    if corrections is None or repair_state is None:
        from . import alignment_corrections, repair_store
        if corrections is None:
            try:
                corr_rows = alignment_corrections.read(video).get(key, [])
            except OSError:
                corr_rows = []
        if repair_state is None:
            try:
                rep_rows = repair_store.read(video)['frames'].get(key, [])
            except OSError:
                rep_rows = []
    if not corr_rows and not rep_rows:
        return faces

    result = list(faces)
    if corr_rows:
        from . import alignment_corrections
        for row in corr_rows:
            corrected = alignment_corrections.face_from_points(
                row['landmarks'], face_type, row.get('source', 'manual'))
            corrected['_correction_anchor'] = row.get('anchor')
            idx = int(row.get('face_idx', 0))
            if row.get('source') == 'propagated':
                idx, safe = alignment_corrections.propagated_target(row, result)
                if not safe:
                    continue
                if idx is None:
                    idx = len(result)
            if 0 <= idx < len(result):
                prev = result[idx]
                prev_id = dict(prev.get('identity') or {})
                if prev_id.get('status') in ('alignment_failed', 'processing_failed', 'not_detected', ''):
                    prev_id = dict(status='identity_unmatched', assignment_source='alignment_correction')
                corrected['face_idx'] = prev.get('face_idx', idx)
                corrected['identity'] = prev_id
                if 'embedding' in prev:
                    corrected['embedding'] = prev['embedding']
                result[idx] = corrected
            elif idx == len(result):
                next_idx = max((f.get('face_idx', -1) for f in result), default=-1) + 1
                corrected['face_idx'] = next_idx
                corrected['identity'] = dict(status='identity_unmatched', assignment_source='alignment_correction')
                result.append(corrected)

    if rep_rows:
        from . import repair_store
        from .alignment_corrections import face_from_points
        for row in sorted(rep_rows, key=lambda r: r['kind'] != 'redetect'):
            idx = repair_store.closest(row['landmarks'], result)
            if row['kind'] == 'redetect':
                idx, safe = repair_store.geometry_match(row, result)
                if not safe:
                    continue
                prev = result[idx] if idx is not None else None
                face = face_from_points(row['landmarks'], face_type, 'manual_repair')
                face['face_rect'] = list(row['face_rect'])
                face['alignment_quality'] = {'ok': True, 'source': 'manual_repair'}
                if prev is not None:
                    face['face_idx'] = prev.get('face_idx', idx)
                    prev_id = dict(prev.get('identity') or {})
                    if prev_id.get('status') in ('alignment_failed', 'processing_failed', 'not_detected', ''):
                        prev_id = dict(status='identity_unmatched', assignment_source='manual_repair')
                    face['identity'] = prev_id
                    if 'embedding' in prev:
                        face['embedding'] = prev['embedding']
                    result[idx] = face
                else:
                    face['face_idx'] = max((f.get('face_idx', -1) for f in result), default=-1) + 1
                    face['identity'] = dict(status='identity_unmatched', assignment_source='manual_repair')
                    result.append(face)
                    idx = len(result) - 1
            if idx is not None and row.get('model_id'):
                result[idx]['identity_override'] = row
                result[idx]['identity'] = dict(
                    status='matched',
                    model=row['model_id'],
                    person_id=row.get('person_id', ''),
                    assignment_source='manual_repair',
                )
    return result


def faces_at(token,frame,mapping,decisions=None,policy=None,record=None,conn=None,
             repair_state=None,corrections=None):
    """读一帧的分析结论，再叠上当前策略、局部修复与人工复核决定。

    分工：
    - 分析记录（体检结果）只读：几何、特征、当时的判定；
    - policy（当前人物/阈值）在这里重算"这张脸是谁"，所以改参考、改阈值不需要重跑分析；
      旧策略下用短断恢复补出来的帧在新策略下无从复核，一律退回"未匹配"，
      宁可少换，也不用过期证据换错人；
    - 局部修复（alignment_corrections / repair_store）按帧号叠加，不作废整片分析；
    - decisions（人工决定）最后盖上去，它的优先级最高。

    decisions/policy 都来自 compile_plan 给的行；不传时行为与旧版完全一致。
    `record`/`conn` 是给批量调用（导出逐帧）用的：一次开库、一条记录读到底，
    否则 900 帧会变成上千次 open/close。
    """
    rows=[record] if record is not None else diag.records(token['jobId'],frame,frame)
    if len(rows)!=1: raise ValueError('此源帧没有完整的身份决定，请重新分析')
    from .alignment_corrections import face_from_points
    faces=[]
    meta=_job_meta(token['jobId'])
    face_type=meta['settings'].get('config',{}).get('face_type','whole_face')
    # 每帧都建的映射只跟"人物参考"有关，与帧号无关，建一次就够。
    allowed={ref.get('person_id'):mapping.get(key,'') for key,ref in meta['settings']['face_db'].items()}
    people=None;stale=False;threshold=.5;ranges=[]
    if policy and policy.get('face_db'):
        people=profiles(policy['face_db'],policy['face_model_map'])
        threshold=policy.get('threshold',.5);ranges=policy.get('threshold_ranges') or []
        if policy.get('reference_signature'):
            from .identity_signatures import reference_policy_from_settings
            basis=meta['settings'].get('reference_signature')
            if not basis:
                basis=meta.get('_reference_signature')
                if not basis:
                    basis=meta['_reference_signature']=reference_policy_from_settings(meta['settings'])
            stale=policy['reference_signature']!=basis
        else:
            stale=bool(policy.get('signature')) and policy['signature']!=token.get('policySignature')
    with ExitStack() as stack:
        # 批量调用时复用调用方的连接；单帧调用（预览）自己开自己关。
        conn = conn if conn is not None else stack.enter_context(
            closing(sqlite3.connect(diag.job_path(token['jobId'])/'analysis.sqlite')))
        diag.ensure_vectors_index(conn)
        # 一次取全帧的人脸特征，别按脸逐条查（900 帧会放大成上千次查询）。
        vectors=dict(conn.execute('SELECT face_idx,embedding FROM identity_vectors WHERE frame_idx=?',(frame,)))
        for idx,rect,points,transform,size in conn.execute('SELECT face_idx,face_rect,landmarks,transform_mat,out_size FROM face_data WHERE frame_idx=? ORDER BY face_idx',(frame,)):
            raw=next((f for f in rows[0]['faces'] if f['face_idx']==idx),None)
            if raw is None: raise ValueError('身份缓存缺少人脸决定')
            identity={k:raw[k] for k in ('status','model','person_id','assignment_source','score','continuity_score') if k in raw}
            vector=vectors.get(idx)
            source=identity.get('assignment_source')
            if people is not None and source not in _PRESERVED_SOURCES:
                if source in _DERIVED_SOURCES and stale:
                    identity=dict(status='identity_unmatched',assignment_source='policy_stale')
                elif source not in _DERIVED_SOURCES and vector:
                    from .export_pipeline import threshold_for_frame as _threshold
                    hit=identify(np.asarray(json.loads(vector),np.float32),people,
                                 _threshold(frame,threshold,ranges))
                    identity=dict(hit,assignment_source='reference')
            pid=identity.get('person_id','')
            if identity.get('status')=='matched' and identity.get('assignment_source')!='manual' and not allowed.get(pid):
                identity.update(status='original_person',model='')
            face=face_from_points(json.loads(points),face_type,'identity_plan')
            face.update(face_rect=json.loads(rect),transform_mat=np.asarray(json.loads(transform)),out_size=size,
                        identity=identity,face_idx=idx,alignment_quality=raw.get('alignment_quality',{'ok':True}))
            if raw.get('geometry_source'):
                face['geometry_source'] = raw['geometry_source']
            if vector: face['embedding']=json.loads(vector)
            faces.append(face)
    faces=_apply_local_repairs(meta['settings'].get('video_path'),frame,faces,face_type,
                               repair_state=repair_state,corrections=corrections)
    if decisions:
        # 人工决定只作用于消费期结果：分析记录不动，所以重新分析不会抹掉它。
        from .identity_decisions import apply as apply_decisions
        faces,_=apply_decisions(faces,decisions,frame)
    return faces


def populate_database(token,database,frame_ids,mapping,zero_based=False,decisions=None,policy=None,skip_frames=None):
    """Use the exact analyzed geometry and assignments; do not rematch per clip.

    整段只开两次库（计划库读、导出库写）：逐帧 open/close 曾让 900 帧白花 35 秒。
    skip_frames：0 基源帧集合（合并导出行内保留原画的区间）。这些帧不写人脸行，
    于是换脸与合成都会跳过它们，导出画面即切帧原样。
    """
    offset=0 if zero_based else 1
    meta=_job_meta(token['jobId'])
    video=meta['settings'].get('video_path')
    repair_state={'revision':0,'frames':{}}
    corrections={}
    if video:
        from . import alignment_corrections, repair_store
        try:
            repair_state=repair_store.read(video)
        except OSError:
            pass
        try:
            corrections=alignment_corrections.read(video)
        except OSError:
            pass
    with closing(sqlite3.connect(diag.job_path(token['jobId'])/'analysis.sqlite')) as plan_conn, \
            closing(sqlite3.connect(database)) as conn:
        diag.ensure_vectors_index(plan_conn)
        conn.execute('DELETE FROM face_data')
        conn.execute('CREATE TABLE IF NOT EXISTS identity_evidence(frame_idx,face_idx,payload,PRIMARY KEY(frame_idx,face_idx))')
        conn.execute('DELETE FROM identity_evidence')
        for index in sorted(frame_ids):
            if skip_frames and index-offset in skip_frames:
                continue
            raw=plan_conn.execute('SELECT payload FROM records WHERE frame_idx=?',(index-offset,)).fetchone()
            if raw is None:
                raise ValueError('此源帧没有完整的身份决定，请重新分析')
            for face in faces_at(token,index-offset,mapping,decisions,policy,
                                 record=json.loads(raw[0]),conn=plan_conn,
                                 repair_state=repair_state,corrections=corrections):
                identity=face['identity']
                conn.execute('INSERT INTO face_data(frame_idx,face_idx,face_rect,landmarks,transform_mat,out_size,model,face_id) VALUES(?,?,?,?,?,?,?,?)',
                    (index,face['face_idx'],json.dumps(face['face_rect']),json.dumps(face['landmarks'].tolist()),json.dumps(face['transform_mat'].tolist()),face['out_size'],identity.get('model',''),identity.get('person_id','')))
                conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)',(index,face['face_idx'],json.dumps(identity)))
        conn.commit()


def calibrated_second_pass(conn,original_refs,people,check=lambda:None):
    """L1（文档阈值）建立锚点后的阈值自动校准与二次判定。

    锚点=只用用户原始参考直认出的脸（assignment_source=reference、清晰度≥60）；
    校准值=它们对「自己人物的原始参考」相似度的 0.5% 分位，夹在 [0.30,0.50]
    （实验规则照 work/ceiling-lab/levers/阈值按已认回脸校准 与
    levers/换ResNet50特征模型/embed_r50.py 的 calibration 实现）。
    校准阈值只用于仍未匹配脸的二次判定，防漂移下限 0.25 照旧（identify_with_floor）。
    L1 锚点与人工/派生来源的行都不动。

    返回可写进 job 元数据的 dict（calibrated_threshold/calibrated_population/
    calibrated_matched）；没有可用锚点时返回 None，不启用校准。
    """
    from .identity_policy import calibrate_threshold, identify_with_floor, CALIBRATION_QUALITY
    diag.ensure_vectors_index(conn)
    sims=[]
    for encoded,quality,payload in conn.execute(
            'SELECT v.embedding,v.quality,e.payload FROM identity_vectors v '
            'JOIN identity_evidence e USING (frame_idx, face_idx)'):
        ev=json.loads(payload)
        if ev.get('assignment_source')!='reference' or ev.get('status') not in ('matched','original_person'):
            continue
        refs=original_refs.get(ev.get('person_id'))
        if refs is None or (quality or 0)<CALIBRATION_QUALITY:
            continue
        vector=np.asarray(json.loads(encoded),np.float32)
        norm=float(np.linalg.norm(vector))
        if vector.ndim!=1 or not np.isfinite(vector).all() or norm<=0:
            continue
        sims.append(float((np.asarray(refs,np.float32)@(vector/norm)).max()))
    threshold=calibrate_threshold(sims)
    if threshold is None:
        return None
    check()
    lifted=[]   # (payload, model, person_id, frame, face)：抬起，同步 face_data
    blocked=[]  # (payload, frame, face)：过了校准阈值但被防漂移下限拦回，只留证据
    for frame,face,encoded,payload in conn.execute(
            "SELECT v.frame_idx,v.face_idx,v.embedding,e.payload FROM identity_vectors v "
            "JOIN identity_evidence e USING (frame_idx, face_idx) "
            "WHERE json_extract(e.payload,'$.status')='identity_unmatched'"):
        ev=json.loads(payload)
        if ev.get('assignment_source') not in (None,'reference'):
            continue      # 派生来源（track/continuity…）不参与二次判定
        vector=np.asarray(json.loads(encoded),np.float32)
        try:
            hit=identify_with_floor(vector,people,threshold,original_refs)
        except ValueError:
            continue      # 坏向量由主判定路径负责记录，不在这里改写
        if hit.get('floor_blocked'):
            ev.update(hit,assignment_source='reference',threshold=round(threshold,4),
                      calibrated=True,floor_blocked=True)
            blocked.append((json.dumps(ev),frame,face))
        elif hit['status'] in ('matched','original_person'):
            ev.update(hit,assignment_source='reference',threshold=round(threshold,4),calibrated=True)
            lifted.append((json.dumps(ev),hit.get('model',''),hit.get('person_id',''),frame,face))
    with conn:
        conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?',
                         ((row[0],row[3],row[4]) for row in lifted))
        conn.executemany('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',
                         ((row[1],row[2],row[3],row[4]) for row in lifted))
        conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?',
                         ((row[0],row[1],row[2]) for row in blocked))
    return dict(calibrated_threshold=round(threshold,4),calibrated_population=len(sims),
                calibrated_matched=len(lifted),calibrated_floor_blocked=len(blocked))


# 自动参考选法（实验规则：work/ceiling-lab/levers/参考链式扩充重选，与
# work/ceiling-lab/eval_ceiling.py 内置 multiround 同一套常量；build_rdiv.py 的
# GATE_FLOOR/二级门是同实验的审查修正）。实验结论：链式不收敛、轮数越多
# weak_outside 越高，5 轮是产品化上限。
REFERENCE_SHARPNESS = 60   # 清晰度（拉普拉斯方差）≥60 才够格当参考（= eval_ceiling.SHARP）
NEW_LOOK_SIM = .75         # 与已有参考相似度 ≥0.75：同一长相，不再收（= eval_ceiling.NEW_LOOK）
SAME_CLUSTER_SIM = .55     # 候选互相 ≥0.55：同簇只取最清晰一张（= eval_ceiling.SAME_LOOK）
ROUND_LIMIT = 12           # 一级/二级/每轮链式各最多收 12 张（= eval_ceiling.diverse limit）
CHAIN_ROUNDS = 5           # 链式扩充轮数上限（产品化上限）
CHAIN_GATE_FLOOR = .6      # 链式候选门槛下限（= build_rdiv.GATE_FLOOR，产品默认阈值 0.5+0.1）


def _pick_diverse(candidates,vectors,quality,existing,limit=ROUND_LIMIT):
    """按长相分散取样（eval_ceiling.diverse 同规则）：清晰度优先；与已有参考相似度
    ≥NEW_LOOK_SIM 的不算新长相；候选之间 ≥SAME_CLUSTER_SIM 视为同一簇，簇内只取
    最清晰的一张；一次最多 limit 张。返回选中的键（输入字典的键）。"""
    picked=[]
    have=np.stack(existing) if len(existing) else None
    for key in sorted(candidates,key=lambda key:(-quality.get(key,0),key)):
        vector=vectors[key]
        if have is not None and float((have@vector).max())>=NEW_LOOK_SIM: continue
        if picked and float((np.stack([vectors[k] for k in picked])@vector).max())>=SAME_CLUSTER_SIM: continue
        picked.append(key)
        if len(picked)>=limit: break
    return picked


def enrich(conn,people,threshold,check=lambda:None,threshold_ranges=None):
    """自动扩充参考：按长相分散取样 + 链式扩充（实验验证过的选法）。

    取代旧的「按帧序取满 5 张」（旧法参考全来自开头同一角度，见
    work/ceiling-lab/BRIEF.md）。规则与 work/ceiling-lab/levers/参考链式扩充重选
    的 5 轮产品化变体一致：

    - 一级候选：用户参考高置信认出的脸（status=matched/original_person、
      assignment_source=reference/auto_reference、对本人原始参考相似度 ≥ 局部阈值+0.1、
      清晰度 ≥REFERENCE_SHARPNESS）；
    - 二级候选：运动轨迹证明过的脸（assignment_source=track），入参考前另过一道
      「对本人原始参考 ≥ 局部阈值」的门（build_rdiv.py:75-77 的审查修正）；
    - 两级都按长相分散取样（_pick_diverse，每级最多 ROUND_LIMIT 张）；
    - 链式扩充：已认出的高分清晰脸可再当参考，门槛 max(局部阈值+0.1, CHAIN_GATE_FLOOR)，
      最多 CHAIN_ROUNDS 轮；链式判定中新认回、且过了防漂移下限的脸才有资格当
      下一轮的锚（切断「豁免认回→当锚→更认回」的自增强）；
    - 抬线（identity_unmatched → auto_reference）全程带防漂移下限（DRIFT_FLOOR，
      对用户原始参考，identity_policy.identify_with_floor），照旧。

    L1 全量分析（analysis_jobs.analyze）与重放（identity_plan._replay）都调本函数，
    改一处两处生效。候选只来自任务自己的判定字段与特征，不读标注（实验的「自动」约束）。
    """
    from .export_pipeline import threshold_for_frame
    extended={pid:dict(model=row['model'],references=list(row['references'])) for pid,row in people.items()}
    picked={pid:[] for pid in people}
    rounds=0;changed=0
    if not people:
        return extended,dict(referenceCount=0,matchedFaces=0,sources=picked,chainRounds=rounds)
    vectors,qualities,evidence={}, {}, {}
    for frame,face,encoded,quality,payload in conn.execute(
            'SELECT v.frame_idx,v.face_idx,v.embedding,v.quality,e.payload '
            'FROM identity_vectors v LEFT JOIN identity_evidence e USING (frame_idx, face_idx)'):
        check()
        vector=np.asarray(json.loads(encoded),np.float32)
        norm=float(np.linalg.norm(vector))
        if vector.ndim!=1 or not np.isfinite(vector).all() or norm<=0: continue
        key=(frame,face)
        vectors[key]=vector/norm
        qualities[key]=quality or 0
        evidence[key]=json.loads(payload) if payload else {}
    def local(frame):
        return threshold_for_frame(frame,threshold,threshold_ranges)
    originals={pid:np.asarray(row['references'],np.float32) for pid,row in people.items()}
    # 一级/二级候选池：资格由任务已有的判定字段决定，再各自过相似度门。
    tier1={pid:[] for pid in people};tier2={pid:[] for pid in people}
    for key in sorted(vectors):
        row=evidence[key];pid=row.get('person_id')
        if pid not in people or qualities[key]<REFERENCE_SHARPNESS: continue
        if row.get('status') not in ('matched','original_person'): continue
        similarity=float((vectors[key]@originals[pid].T).max())
        source=row.get('assignment_source')
        if source in ('reference','auto_reference') and similarity>=local(key[0])+.1: tier1[pid].append(key)
        elif source=='track' and similarity>=local(key[0]): tier2[pid].append(key)
    def take(pid,stage,keys):
        for key in keys:
            extended[pid]['references'].append(vectors[key])
            picked[pid].append(dict(frame=key[0],face=key[1],stage=stage))
    for pid in people:
        refs=extended[pid]['references']
        take(pid,'tier1',_pick_diverse(tier1[pid],vectors,qualities,refs))
        take(pid,'tier2',_pick_diverse(tier2[pid],vectors,qualities,refs))
    pool=sorted(key for key,row in evidence.items() if row.get('status')=='identity_unmatched'
                and row.get('assignment_source')=='reference')
    eligible={pid:{key for key,row in evidence.items() if row.get('status') in ('matched','original_person')
                   and row.get('person_id')==pid} for pid in people}
    # 链式扩充：每轮先收参考，再用增长后的参考集把未匹配脸认回一遍（带防漂移下限），
    # 认回的脸下一轮才有资格当锚；没有新参考时提前收敛。
    for index in range(CHAIN_ROUNDS):
        added=[]
        for pid in people:
            if not eligible[pid]: continue
            refs=extended[pid]['references']
            have=np.stack(refs)
            gate=[key for key in sorted(eligible[pid]) if qualities[key]>=REFERENCE_SHARPNESS
                  and float((have@vectors[key]).max())>=max(local(key[0])+.1,CHAIN_GATE_FLOOR)]
            keys=_pick_diverse(gate,vectors,qualities,refs)
            take(pid,'chain_r%d'%(index+1),keys)
            added+=keys
        if not added: break
        rounds=index+1
        for key in pool:
            check()
            hit=identify_with_floor(vectors[key],extended,local(key[0]),originals,floor=DRIFT_FLOOR)
            if hit['status'] in ('matched','original_person'): eligible[hit['person_id']].add(key)
    # 抬线：新参考能认回、又没被防漂移下限拦回的未匹配脸，改成 auto_reference。
    lifted=[];assigned=[]
    for frame,face in pool:
        check()
        hit=identify_with_floor(vectors[frame,face],extended,local(frame),originals,floor=DRIFT_FLOOR)
        if hit.get('floor_blocked') or hit['status'] not in ('matched','original_person'): continue
        row=dict(evidence[frame,face])
        row.update(hit,assignment_source='auto_reference')
        lifted.append((json.dumps(row),frame,face))
        assigned.append((hit.get('model',''),hit['person_id'],frame,face))
        changed+=1
    with conn:
        conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?',lifted)
        conn.executemany('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',assigned)
    return extended,dict(referenceCount=sum(map(len,picked.values())),matchedFaces=changed,
                         sources=picked,chainRounds=rounds)
