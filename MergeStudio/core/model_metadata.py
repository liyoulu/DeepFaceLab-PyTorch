"""Read DFM input dimensions and recorded architecture without loading weights."""
from functools import lru_cache
from pathlib import Path
import re


def _varint(stream):
    result = 0
    for shift in range(0, 70, 7):
        byte = stream.read(1)
        if not byte:
            raise ValueError("Truncated protobuf")
        result |= (byte[0] & 127) << shift
        if byte[0] < 128:
            return result
    raise ValueError("Invalid protobuf integer")


def _messages(stream, end, fields):
    """Yield selected length-delimited fields and seek over weights and nodes."""
    while stream.tell() < end:
        tag = _varint(stream)
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            _varint(stream)
            continue
        length = _varint(stream) if wire == 2 else {1: 8, 5: 4}.get(wire)
        if not field or length is None or stream.tell() + length > end:
            raise ValueError("Invalid protobuf field")
        stop = stream.tell() + length
        if wire == 2 and field in fields:
            yield field, length, stop
        stream.seek(stop)


@lru_cache(maxsize=128)
def _dfm_metadata(path, size, modified):
    from onnx import StringStringEntryProto, ValueInfoProto
    resolution = None
    metadata = {}
    markers = set()
    with path.open("rb") as stream:
        # ModelProto.graph = 7, ModelProto.metadata_props = 14.
        for field, length, stop in _messages(stream, size, {7, 14}):
            if field == 7:
                # GraphProto.initializer = 5, GraphProto.input = 11, TensorProto.name = 8.
                for graph_field, graph_length, graph_stop in _messages(stream, stop, {5, 11}):
                    if graph_field == 5:
                        for _, name_length, _ in _messages(stream, graph_stop, {8}):
                            if name_length <= 4096:
                                name = stream.read(name_length).decode("utf-8", errors="replace")
                                markers.update(re.findall(r"(?i)(?:^|[/_.-])(decoder_src|decoder_dst|inter_ab|inter_b)(?=$|[/_.:-])",
                                                          name.casefold()))
                    elif resolution is None and graph_length <= 65536:
                        tensor = ValueInfoProto.FromString(stream.read(graph_length)).type.tensor_type
                        dims = [dim.dim_value for dim in tensor.shape.dim]
                        if len(dims) == 4 and dims[-1] == 3 and min(dims[1:3]) > 0:
                            resolution = [dims[2], dims[1]]
                        elif len(dims) == 4 and dims[1] == 3 and min(dims[2:]) > 0:
                            resolution = [dims[3], dims[2]]
            elif length <= 65536:
                item = StringStringEntryProto.FromString(stream.read(length))
                if item.value.strip():
                    metadata[item.key.casefold()] = item.value.strip()[:80]
    architecture = next((metadata[key] for key in ("architecture", "model_architecture", "archi", "model_type")
                         if key in metadata), None)
    if architecture is None:
        if {"inter_ab", "inter_b"} <= markers:
            architecture = "LIAE 系列"
        elif {"decoder_src", "decoder_dst"} <= markers:
            architecture = "DF 系列"
    return resolution, architecture


def model_parameters(path: Path):
    family = re.search(r"(?:^|[ _.-])(SAEHD|AMP|DFSingle|DeepFakeLarge|LIAELarge)(?=$|[ _.-])", path.stem, re.I)
    resolution = architecture = None
    if path.suffix.lower() == ".dfm":
        try:
            from google.protobuf.message import DecodeError
        except ImportError:
            pass
        else:
            try:
                stat = path.stat()
                resolution, architecture = _dfm_metadata(path, stat.st_size, stat.st_mtime_ns)
            except (OSError, ValueError, ImportError, DecodeError):
                pass
    return {"resolution": resolution, "architecture": architecture or (family[1] if family else None)}
