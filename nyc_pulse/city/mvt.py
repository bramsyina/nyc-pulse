"""Mapbox Vector Tiles: write (and read back) the tiles MapLibre draws.

A vector tile is a small protobuf message (the Mapbox Vector Tile spec 2.1):
layers of features, each with a geometry in tile units (0..4096 across) and
properties stored as indexes into the layer's key and value lists. We write
the bytes ourselves: it's a short, well-documented format, and this keeps the
build free of compilers and extra packages. decode() reads them back, for the
tests and for the build's own check before a new tile set goes live.

Geometries are lists of rings/lines of integer (x, y) points; polygons are
lists of polygons, each a list of rings (outer first, then holes).
"""

from dataclasses import dataclass, field

EXTENT = 4096
POINT, LINESTRING, POLYGON = 1, 2, 3


@dataclass
class Feature:
    kind: int  # POINT, LINESTRING or POLYGON
    geometry: list  # points: [(x, y)], lines: [[(x, y), ...]], polygons: [[ring, hole, ...], ...]
    properties: dict = field(default_factory=dict)


# --- protobuf basics -----------------------------------------------------------------

def _varint(n: int, out: bytearray) -> None:
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def _key(field_number: int, wire_type: int, out: bytearray) -> None:
    _varint((field_number << 3) | wire_type, out)


def _bytes_field(field_number: int, data: bytes, out: bytearray) -> None:
    _key(field_number, 2, out)
    _varint(len(data), out)
    out += data


def _zigzag(n: int) -> int:
    return (n << 1) ^ (n >> 31)


def _packed(field_number: int, numbers: list[int], out: bytearray) -> None:
    body = bytearray()
    for n in numbers:
        _varint(n, body)
    _bytes_field(field_number, bytes(body), out)


# --- geometry ------------------------------------------------------------------------

def _signed_area(ring: list) -> float:
    """The spec's area formula, in tile units (y points down)."""
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1])) / 2


def _clean(ring: list, closed: bool) -> list:
    """Drop repeated points (and the closing point of a ring)."""
    points = []
    for p in ring:
        if not points or p != points[-1]:
            points.append(p)
    if closed and len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return points


def _encode_geometry(feature: Feature) -> list[int]:
    commands: list[int] = []
    cx = cy = 0

    def move(points, close):
        nonlocal cx, cy
        x, y = points[0]
        commands.extend([(1 & 0x7) | (1 << 3), _zigzag(x - cx), _zigzag(y - cy)])
        cx, cy = x, y
        commands.append((2 & 0x7) | ((len(points) - 1) << 3))
        for x, y in points[1:]:
            commands.extend([_zigzag(x - cx), _zigzag(y - cy)])
            cx, cy = x, y
        if close:
            commands.append((7 & 0x7) | (1 << 3))

    if feature.kind == POINT:
        commands.append((1 & 0x7) | (len(feature.geometry) << 3))
        for x, y in feature.geometry:
            commands.extend([_zigzag(x - cx), _zigzag(y - cy)])
            cx, cy = x, y
    elif feature.kind == LINESTRING:
        for line in feature.geometry:
            line = _clean(line, closed=False)
            if len(line) >= 2:
                move(line, close=False)
    else:
        for polygon in feature.geometry:
            for k, ring in enumerate(polygon):
                ring = _clean(ring, closed=True)
                if len(ring) < 3:
                    if k == 0:
                        break  # no outer ring left: skip the holes too
                    continue
                area = _signed_area(ring)
                if area == 0:
                    if k == 0:
                        break
                    continue
                # Outer rings have a positive area, holes a negative one.
                if (k == 0) != (area > 0):
                    ring = ring[::-1]
                move(ring, close=True)
    return commands


def _encode_value(value) -> bytes:
    out = bytearray()
    if isinstance(value, bool):
        _key(7, 0, out)
        _varint(int(value), out)
    elif isinstance(value, int):
        if value >= 0:
            _key(5, 0, out)  # uint_value
            _varint(value, out)
        else:
            _key(6, 0, out)  # sint_value
            _varint((value << 1) ^ (value >> 63), out)
    elif isinstance(value, float):
        import struct
        _key(3, 1, out)  # double_value
        out += struct.pack("<d", value)
    else:
        _bytes_field(1, str(value).encode(), out)
    return bytes(out)


def encode(layers: dict[str, list[Feature]], extent: int = EXTENT) -> bytes:
    """{layer name: features} -> tile bytes. Empty layers are left out."""
    tile = bytearray()
    for name, features in layers.items():
        keys: dict[str, int] = {}
        values: dict[tuple, int] = {}
        body = bytearray()
        _key(15, 0, body)
        _varint(2, body)  # spec version 2
        _bytes_field(1, name.encode(), body)
        written = 0
        for feature in features:
            geometry = _encode_geometry(feature)
            if not geometry:
                continue
            tags = []
            for key, value in feature.properties.items():
                if value is None:
                    continue
                tags.append(keys.setdefault(key, len(keys)))
                tags.append(values.setdefault((type(value).__name__, value), len(values)))
            message = bytearray()
            if tags:
                _packed(2, tags, message)
            _key(3, 0, message)
            _varint(feature.kind, message)
            _packed(4, geometry, message)
            _bytes_field(2, bytes(message), body)
            written += 1
        if not written:
            continue
        for key in keys:
            _bytes_field(3, key.encode(), body)
        for (_, value) in values:
            _bytes_field(4, _encode_value(value), body)
        _key(5, 0, body)
        _varint(extent, body)
        _bytes_field(3, bytes(body), tile)
    return bytes(tile)


# --- reading back --------------------------------------------------------------------

def _read_varint(data: bytes, i: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        byte = data[i]
        i += 1
        result |= (byte & 0x7F) << shift
        if byte < 0x80:
            return result, i
        shift += 7


def _fields(data: bytes):
    i = 0
    while i < len(data):
        key, i = _read_varint(data, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _read_varint(data, i)
        elif wire == 1:
            value, i = data[i:i + 8], i + 8
        elif wire == 2:
            length, i = _read_varint(data, i)
            value, i = data[i:i + length], i + length
        elif wire == 5:
            value, i = data[i:i + 4], i + 4
        else:
            raise ValueError(f"unknown wire type {wire}")
        yield number, value


def _unpack(data: bytes) -> list[int]:
    numbers, i = [], 0
    while i < len(data):
        n, i = _read_varint(data, i)
        numbers.append(n)
    return numbers


def _decode_value(data: bytes):
    import struct
    for number, value in _fields(data):
        if number == 1:
            return value.decode()
        if number == 3:
            return struct.unpack("<d", value)[0]
        if number == 2:
            return struct.unpack("<f", value)[0]
        if number in (4, 5):
            return value
        if number == 6:
            return (value >> 1) ^ -(value & 1)
        if number == 7:
            return bool(value)
    return None


def _decode_geometry(kind: int, commands: list[int]) -> list:
    parts, current = [], []
    x = y = i = 0
    while i < len(commands):
        command, count = commands[i] & 7, commands[i] >> 3
        i += 1
        if command in (1, 2):
            for _ in range(count):
                dx, dy = commands[i], commands[i + 1]
                i += 2
                x += (dx >> 1) ^ -(dx & 1)
                y += (dy >> 1) ^ -(dy & 1)
                if command == 1 and kind != POINT:
                    if current:
                        parts.append(current)
                    current = []
                current.append((x, y))
        elif command == 7:
            parts.append(current)
            current = []
    if current:
        parts.append(current)
    if kind == POINT:
        return [p for part in parts for p in part]
    return parts


def decode(data: bytes) -> dict[str, list[Feature]]:
    """Tile bytes -> {layer name: features}; polygons come back as plain rings."""
    layers = {}
    for number, layer_bytes in _fields(data):
        if number != 3:
            continue
        name, keys, values, raw = "", [], [], []
        for n, value in _fields(layer_bytes):
            if n == 1:
                name = value.decode()
            elif n == 2:
                raw.append(value)
            elif n == 3:
                keys.append(value.decode())
            elif n == 4:
                values.append(_decode_value(value))
        features = []
        for feature_bytes in raw:
            tags, kind, geometry = [], 0, []
            for n, value in _fields(feature_bytes):
                if n == 2:
                    tags = _unpack(value)
                elif n == 3:
                    kind = value
                elif n == 4:
                    geometry = _unpack(value)
            properties = {keys[tags[k]]: values[tags[k + 1]] for k in range(0, len(tags), 2)}
            features.append(Feature(kind, _decode_geometry(kind, geometry), properties))
        layers[name] = features
    return layers


def ring_area(ring: list) -> float:
    """Signed area as the spec counts it (outer rings positive)."""
    return _signed_area(ring)
