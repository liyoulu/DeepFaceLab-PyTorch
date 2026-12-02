"""The preview and export share the same explicit identity threshold policy."""
from .identity_policy import profiles, identify
from . import repair_store, merge_diagnostics as diag


def prepare(video, frame_idx, image, faces, request, evidence=None, repair_state=None):
    from .export_pipeline import _identity_crop
    from .face_embedder import compute_embedding
    result = repair_store.overlay(video,frame_idx,faces,state=repair_state)
    mode = getattr(request,'person_mode',None)
    if mode not in (None,'single','multi','unknown'):
        raise ValueError('未知的片段人物模式')
    single = mode == 'single'
    selected = mode in ('multi','unknown') or not single and getattr(request,'identity_scope','all') == 'selected'
    people = profiles(getattr(request,'identity_references',{}),getattr(request,'identity_models',{}),diag.source_key(video)) if selected else {}
    if selected and not people and mode is None:
        raise ValueError('指定人物模式需要有效人物参考，请先准备参考或选择全部人脸')
    # Frame-local face numbers are not stable identities. Only the explicit
    # selected-person policy and applied repairs may choose a per-face model.
    accepted, mapping = [], {}
    for idx, face in enumerate(result):
        if not face.get('alignment_quality',{}).get('ok',True):
            face['identity'] = {'status':'alignment_failed'}
            continue
        override = face.get('identity_override')
        if override:
            identity = dict(status='matched',model=override['model_id'],person_id=override['person_id'],assignment_source='manual')
        elif selected:
            if people:
                vector=compute_embedding(_identity_crop(image,face['landmarks']));face['embedding']=vector.tolist()
                identity=identify(vector,people,request.identity_threshold)
            else: identity=dict(status='identity_unmatched',model='',person_id='')
        elif single and (len(result) != 1 or (evidence or {}).get('raw_detections', 1) not in (None, 1)):
            identity = dict(status='identity_ambiguous', assignment_source='segment_single')
        else:
            identity = dict(status='matched',assignment_source='segment_single' if single else 'all_faces')
        face['identity'] = identity
        if identity['status']=='matched':
            accepted.append(idx)
            if identity.get('model'):
                mapping[idx] = identity['model']
    if not selected and not single:
        request.selected_faces = []
    if selected or single:
        request.selected_faces = [i for i in accepted if not request.selected_faces or i in request.selected_faces] or [-1]
    request.face_model_map = mapping
    return result
