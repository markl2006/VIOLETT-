#!/usr/bin/env python3
"""V8 export checks for binary glTF 2.0, with no third-party dependencies.

The checks cover data that affects the character pipeline. They do not certify
glTF conformance, image decoding, visual quality, or renderer playback.
"""

import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import repeat
import json
import math
from pathlib import Path
import struct
from urllib.parse import unquote, unquote_to_bytes, urlsplit


WEIGHT_TOLERANCE = 1e-4
COMPONENTS = {5120: 'b', 5121: 'B', 5122: 'h', 5123: 'H', 5125: 'I', 5126: 'f'}
VECTOR_WIDTH = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}
MATRIX_WIDTH = {'MAT2': 2, 'MAT3': 3, 'MAT4': 4}
OUTPUT_SHAPES = {'translation': 'VEC3', 'scale': 'VEC3', 'rotation': 'VEC4', 'weights': 'SCALAR'}
TEXTURE_SOURCE_EXTENSIONS = {'KHR_texture_basisu', 'EXT_texture_webp', 'MSFT_texture_dds'}
SUPPORTED_REQUIRED_EXTENSIONS = TEXTURE_SOURCE_EXTENSIONS | {
    'KHR_mesh_quantization', 'KHR_texture_transform', 'KHR_materials_unlit',
    'KHR_materials_specular', 'KHR_materials_emissive_strength',
}
PAYLOAD_EXTENSIONS = {'KHR_draco_mesh_compression', 'EXT_meshopt_compression', 'KHR_meshopt_compression'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer(value, label, minimum=0):
    require(type(value) is int and value >= minimum, f'{label} must be an integer >= {minimum}')
    return value


def reference(items, index, label):
    index = integer(index, label)
    require(index < len(items), f'{label} index {index} is out of range')
    require(items[index] is not None, f'{label} index {index} has invalid data')
    return items[index]


def reject_json_constant(value):
    raise ValueError(f'invalid JSON numeric constant {value}')


def read_glb(path):
    data = memoryview(path.read_bytes())
    require(len(data) >= 20, 'truncated GLB header or first chunk')
    magic, version, size = struct.unpack_from('<4sII', data)
    require((magic, version, size) == (b'glTF', 2, len(data)), 'invalid GLB magic, version or total length')
    position = 12
    chunks = []
    while position < len(data):
        require(position + 8 <= len(data), 'truncated GLB chunk header')
        size, kind = struct.unpack_from('<I4s', data, position)
        start = position + 8
        position = start + size
        require(size % 4 == 0 and position <= len(data), 'invalid GLB chunk length')
        chunks.append((kind, data[start:position]))

    kinds = [kind for kind, _ in chunks]
    require(kinds[0] == b'JSON' and kinds.count(b'JSON') == 1, 'GLB needs one JSON chunk in first position')
    require(b'BIN\0' not in kinds or (kinds.count(b'BIN\0') == 1 and kinds[1] == b'BIN\0'),
            'GLB BIN chunk must occur once in second position')
    document = json.loads(bytes(chunks[0][1]).decode('utf-8'), parse_constant=reject_json_constant)
    require(isinstance(document, dict), 'GLB JSON is not an object')
    require(document['asset']['version'] == '2.0' and document['asset'].get('minVersion', '2.0') == '2.0',
            'unsupported glTF asset version')
    binary = chunks[1][1] if b'BIN\0' in kinds else None
    return document, binary


def load_uri(uri, directory):
    require(isinstance(uri, str) and uri, 'resource URI must be a nonempty string')
    if uri.startswith('data:'):
        metadata, separator, payload = uri[5:].partition(',')
        require(separator, 'malformed data URI')
        payload = unquote_to_bytes(payload)
        if metadata.lower().endswith(';base64'):
            payload = base64.b64decode(payload, validate=True)
        return memoryview(payload), metadata.split(';')[0] or None

    url = urlsplit(uri)
    require(not (url.scheme or url.netloc or url.query or url.fragment), 'resource URI must be local to the GLB')
    resource = (directory / unquote(url.path)).resolve()
    require(resource.is_relative_to(directory), 'resource URI escapes the GLB directory')
    require(resource.is_file(), f'missing resource {uri}')
    return memoryview(resource.read_bytes()), None


@dataclass(frozen=True)
class BufferView:
    data: memoryview
    offset: int
    stride: int | None


def read_view(view, buffers):
    data = reference(buffers, view['buffer'], 'buffer')
    offset = integer(view.get('byteOffset', 0), 'view byteOffset')
    length = integer(view['byteLength'], 'view byteLength', 1)
    require(offset + length <= len(data), 'view exceeds declared buffer byteLength')
    stride = view.get('byteStride')
    if 'byteStride' in view:
        stride = integer(stride, 'view byteStride', 4)
        require(stride <= 252 and stride % 4 == 0, 'view byteStride must be a multiple of 4 through 252')
    return BufferView(data[offset:offset + length], offset, stride)


@dataclass(frozen=True)
class Layout:
    decoder: struct.Struct
    component_size: int
    element_stride: int
    alignment: int

    @classmethod
    def from_type(cls, component, shape):
        require(component in COMPONENTS, f'unsupported accessor componentType {component}')
        symbol = COMPONENTS[component]
        size = struct.calcsize('<' + symbol)
        if shape in VECTOR_WIDTH:
            width = VECTOR_WIDTH[shape]
            return cls(struct.Struct('<' + symbol * width), size, size * width, size)
        require(shape in MATRIX_WIDTH, f'unsupported accessor type {shape}')
        width = MATRIX_WIDTH[shape]
        column_size = width * size
        padding = -column_size % 4
        column = symbol * width
        # Final column padding may be omitted at the end of the view.
        fmt = ('x' * padding).join([column] * width)
        return cls(struct.Struct('<' + fmt), size, (column_size + padding) * width, 4)


def read_rows(view, offset, count, layout, *, packed=False):
    offset = integer(offset, 'accessor byteOffset')
    stride = view.stride if view.stride is not None else layout.element_stride
    require(not packed or view.stride is None, 'sparse accessor data must be tightly packed')
    require(stride >= layout.element_stride and stride % layout.component_size == 0,
            'view byteStride is incompatible with accessor element size')
    require(offset % layout.component_size == 0 and (view.offset + offset) % layout.alignment == 0,
            'misaligned accessor byteOffset')
    end = offset + stride * (count - 1) + layout.decoder.size
    require(end <= len(view.data), 'accessor exceeds buffer view byteLength')
    return view.data[offset:end], stride


def iter_rows(data, stride, decoder):
    if stride == decoder.size:
        return decoder.iter_unpack(data)
    return (decoder.unpack_from(data, offset) for offset in range(0, len(data), stride))


@dataclass(frozen=True)
class Accessor:
    component: int
    shape: str
    count: int
    normalized: bool
    layout: Layout
    data: tuple | None
    sparse: dict

    def rows(self):
        if self.data is None:
            zeros = self.layout.decoder.unpack(bytes(self.layout.decoder.size))
            source = repeat(zeros, self.count)
        else:
            source = iter_rows(*self.data, self.layout.decoder)
        if not self.sparse:
            return source
        return (self.sparse.get(i, row) for i, row in enumerate(source))


def read_accessor(accessor, views):
    shape = accessor['type']
    component = integer(accessor['componentType'], 'componentType')
    layout = Layout.from_type(component, shape)
    count = integer(accessor['count'], 'accessor count', 1)
    normalized = accessor.get('normalized', False)
    require(type(normalized) is bool and (not normalized or component in {5120, 5121, 5122, 5123}),
            'invalid normalized flag for accessor component type')

    data = None
    if 'bufferView' in accessor:
        view = reference(views, accessor['bufferView'], 'bufferView')
        data = read_rows(view, accessor.get('byteOffset', 0), count, layout)
    else:
        require('byteOffset' not in accessor, 'accessor has a byteOffset without a bufferView')

    replacements = {}
    if 'sparse' in accessor:
        sparse = accessor['sparse']
        sparse_count = integer(sparse['count'], 'sparse count', 1)
        require(sparse_count <= count, 'sparse count exceeds accessor count')
        indices, values = sparse['indices'], sparse['values']
        index_component = indices['componentType']
        require(index_component in {5121, 5123, 5125}, 'sparse indices must have unsigned integer components')
        index_layout = Layout.from_type(index_component, 'SCALAR')
        index_view = reference(views, indices['bufferView'], 'sparse index bufferView')
        value_view = reference(views, values['bufferView'], 'sparse value bufferView')
        index_data = read_rows(index_view, indices.get('byteOffset', 0), sparse_count, index_layout, packed=True)
        value_data = read_rows(value_view, values.get('byteOffset', 0), sparse_count, layout, packed=True)
        previous = -1
        for (index,), value in zip(iter_rows(*index_data, index_layout.decoder), iter_rows(*value_data, layout.decoder)):
            require(previous < index < count, 'sparse indices must be strictly increasing and within accessor count')
            replacements[index] = value
            previous = index
    return Accessor(component, shape, count, normalized, layout, data, replacements)


def check_image(image, views, directory):
    require(('uri' in image) != ('bufferView' in image), 'image needs exactly one URI or bufferView')
    mime = image.get('mimeType')
    if 'bufferView' in image:
        view = reference(views, image['bufferView'], 'image bufferView')
        require(view.stride is None and mime, 'embedded image requires a MIME type and a non-strided view')
        data = view.data
    else:
        data, uri_mime = load_uri(image['uri'], directory)
        require(not mime or not uri_mime or mime == uri_mime, 'image MIME type disagrees with data URI')
        mime = mime or uri_mime

    header = bytes(data[:16])
    if header.startswith(b'\x89PNG\r\n\x1a\n'):
        kind = 'image/png'
    elif header.startswith(b'\xff\xd8\xff'):
        kind = 'image/jpeg'
    elif header.startswith(b'RIFF') and header[8:12] == b'WEBP':
        kind = 'image/webp'
    elif header.startswith(b'\xabKTX 20\xbb\r\n\x1a\n'):
        kind = 'image/ktx2'
    elif header.startswith(b'DDS '):
        kind = 'image/vnd-ms.dds'
    else:
        raise ValueError('missing or unsupported image signature')
    require(len(data) > len(header), 'truncated image data')
    require(not mime or mime == kind, f'image declares {mime} but begins with a {kind} signature')
    return {'mime': kind, 'storage': 'bufferView' if 'bufferView' in image else 'uri', 'bytes': len(data)}


def check_texture(texture, images, samplers):
    if 'sampler' in texture:
        reference(samplers, texture['sampler'], 'texture sampler')
    sources = [texture['source']] if 'source' in texture else []
    for name, extension in texture.get('extensions', {}).items():
        if name in TEXTURE_SOURCE_EXTENSIONS:
            sources.append(extension['source'])
    require(sources, 'texture has no image source')
    for source in sources:
        reference(images, source, 'texture image')


def check_material_textures(value, textures, path='material'):
    for key, child in value.items():
        if key == 'extras':
            continue
        if key.endswith('Texture'):
            reference(textures, child['index'], f'{path}.{key}')
        if isinstance(child, dict):
            check_material_textures(child, textures, f'{path}.{key}')


def check_node(node):
    dimensions = {'matrix': 16, 'translation': 3, 'rotation': 4, 'scale': 3}
    for key, width in dimensions.items():
        if key in node:
            values = node[key]
            require(isinstance(values, list) and len(values) == width and all(
                type(value) in (int, float) and math.isfinite(value) for value in values), f'invalid or non-finite {key}')


def check_mesh(mesh, accessors, materials):
    require(mesh['primitives'], 'mesh needs at least one primitive')
    for i, primitive in enumerate(mesh['primitives']):
        attributes = primitive['attributes']
        position = reference(accessors, attributes['POSITION'], f'primitive {i} POSITION')
        for name, index in attributes.items():
            accessor = reference(accessors, index, f'primitive {i} {name}')
            require(accessor.count == position.count, f'primitive {i} {name} count differs from POSITION')
        if 'indices' in primitive:
            indices = reference(accessors, primitive['indices'], f'primitive {i} indices')
            require(indices.shape == 'SCALAR' and indices.component in {5121, 5123, 5125} and not indices.normalized,
                    f'primitive {i} indices must be unsigned non-normalized SCALAR')
            require(all(index < position.count for (index,) in indices.rows()),
                    f'primitive {i} index exceeds POSITION count')
        if 'material' in primitive:
            reference(materials, primitive['material'], f'primitive {i} material')
        for j, target in enumerate(primitive.get('targets', [])):
            for name, index in target.items():
                require(name in attributes, f'primitive {i} morph {j} has no base {name} attribute')
                accessor = reference(accessors, index, f'primitive {i} morph {j} {name}')
                require(accessor.count == position.count, f'primitive {i} morph {j} count differs from POSITION')


def check_skin(skin, nodes, accessors):
    joints = skin['joints']
    require(isinstance(joints, list) and joints, 'skin needs a nonempty joint list')
    require(len(joints) == len(set(joints)), 'skin repeats a joint node')
    for joint in joints:
        reference(nodes, joint, 'joint node')
    if 'skeleton' in skin:
        reference(nodes, skin['skeleton'], 'skeleton node')
    if 'inverseBindMatrices' in skin:
        binds = reference(accessors, skin['inverseBindMatrices'], 'inverse bind matrix accessor')
        require(binds.component == 5126 and binds.shape == 'MAT4' and binds.count >= len(joints),
                'inverse bind matrices must be FLOAT MAT4 with at least one matrix per joint')
        require(all(math.isfinite(value) for row in binds.rows() for value in row), 'non-finite inverse bind matrix')


def check_weights(primitive, joint_count, accessors):
    attributes = primitive['attributes']
    position = reference(accessors, attributes['POSITION'], 'position accessor')
    joint_names = {name for name in attributes if name.startswith('JOINTS_')}
    weight_names = {name for name in attributes if name.startswith('WEIGHTS_')}
    set_count = len(joint_names)
    require(set_count and joint_names == {f'JOINTS_{i}' for i in range(set_count)} and
            weight_names == {f'WEIGHTS_{i}' for i in range(set_count)}, 'missing or unpaired consecutive JOINTS/WEIGHTS sets')

    joint_rows = []
    weight_rows = []
    divisors = []
    for i in range(set_count):
        joints = reference(accessors, attributes[f'JOINTS_{i}'], 'JOINTS accessor')
        weights = reference(accessors, attributes[f'WEIGHTS_{i}'], 'WEIGHTS accessor')
        require(joints.shape == 'VEC4' and joints.component in {5121, 5123} and not joints.normalized,
                f'JOINTS_{i} is not unsigned non-normalized VEC4')
        require(weights.shape == 'VEC4' and (weights.component == 5126 or
                (weights.component in {5121, 5123} and weights.normalized)),
                f'WEIGHTS_{i} is not FLOAT or normalized unsigned VEC4')
        require(joints.count == weights.count == position.count, f'joint and weight counts differ from POSITION in set {i}')
        divisors.append({5121: 255, 5123: 65535, 5126: 1}[weights.component])
        joint_rows.append(joints.rows())
        weight_rows.append(weights.rows())

    bad_joints = 0
    bad_weights = 0
    bad_sums = 0
    first_bad = None
    max_sum_error = 0.0
    # Quantized weights can sum to exactly one before conversion to float.
    # This allowance covers floating-point arithmetic in the check itself.
    tolerance = WEIGHT_TOLERANCE if 1 in divisors else 1e-12
    for index, (vertices, influences) in enumerate(zip(zip(*joint_rows), zip(*weight_rows))):
        if any(joint >= joint_count for row in vertices for joint in row):
            bad_joints += 1
            if first_bad is None:
                first_bad = index
        if any(not math.isfinite(value) or value < 0 or value > divisor
               for row, divisor in zip(influences, divisors) for value in row):
            bad_weights += 1
            if first_bad is None:
                first_bad = index
            continue
        sum_error = abs(math.fsum(sum(row) / divisor for row, divisor in zip(influences, divisors)) - 1)
        max_sum_error = max(max_sum_error, sum_error)
        if sum_error > tolerance:
            bad_sums += 1
            if first_bad is None:
                first_bad = index
    require(not (bad_joints or bad_weights or bad_sums),
            f'{bad_joints} vertices with out-of-range joint indices, {bad_weights} with invalid weights, '
            f'{bad_sums} with non-normalized sums (tolerance {tolerance:g}, max error {max_sum_error:.6g}, '
            f'first invalid vertex {first_bad})')
    return {'vertices': position.count, 'weight_sets': set_count, 'max_weight_sum_error': max_sum_error}


def sampler_data(sampler, accessors):
    timestamps = reference(accessors, sampler['input'], 'input accessor')
    output = reference(accessors, sampler['output'], 'output accessor')
    require(timestamps.shape == 'SCALAR' and timestamps.component == 5126, 'timestamps must be FLOAT SCALAR')
    require(output.component == 5126, 'animation output must use FLOAT components')
    previous = -1.0
    for (timestamp,) in timestamps.rows():
        require(math.isfinite(timestamp) and timestamp >= 0 and timestamp > previous,
                'timestamps must be finite, nonnegative and strictly increasing')
        previous = timestamp
    require(all(math.isfinite(value) for row in output.rows() for value in row), 'non-finite animation output')
    interpolation = sampler.get('interpolation', 'LINEAR')
    require(interpolation in {'LINEAR', 'STEP', 'CUBICSPLINE'}, 'unsupported animation interpolation')
    require(interpolation != 'CUBICSPLINE' or timestamps.count >= 2, 'CUBICSPLINE requires at least two timestamps')
    return timestamps.count, output, 3 if interpolation == 'CUBICSPLINE' else 1


def check_channel(channel, samplers, nodes, meshes):
    key_count, output, multiplier = reference(samplers, channel['sampler'], 'animation sampler')
    target = channel['target']
    node = reference(nodes, target['node'], 'animation target node')
    path = target['path']
    require(path in OUTPUT_SHAPES, f'unsupported animation path {path}')
    shape = OUTPUT_SHAPES[path]
    if path == 'weights':
        mesh = reference(meshes, node['mesh'], 'morph mesh')
        target_counts = {len(primitive.get('targets', [])) for primitive in mesh['primitives']}
        require(len(target_counts) == 1 and 0 not in target_counts, 'inconsistent or absent morph targets')
        multiplier *= target_counts.pop()
    require(output.shape == shape, f'{path} output is {output.shape}, expected {shape}')
    require(output.count == key_count * multiplier,
            f'{path} output count {output.count}, expected {key_count * multiplier} ({key_count} keys x {multiplier})')


@contextmanager
def capture(report, label):
    try:
        yield
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError, struct.error) as exc:
        report['errors'].append(f'{label}: {exc}')


def inspect_document(document, binary, directory, report):
    arrays = {}
    for name in ('buffers', 'bufferViews', 'accessors', 'nodes', 'skins', 'meshes', 'animations',
                 'images', 'textures', 'materials', 'samplers'):
        values = document.get(name, [])
        require(isinstance(values, list) and all(isinstance(value, dict) for value in values),
                f'{name} must be an array of objects')
        arrays[name] = values
    report['counts'] = {name: len(values) for name, values in arrays.items()}
    report['generator'] = document['asset'].get('generator')
    report['extensions_used'] = document.get('extensionsUsed', [])
    unsupported = (set(document.get('extensionsRequired', [])) - SUPPORTED_REQUIRED_EXTENSIONS) | (
        set(report['extensions_used']) & PAYLOAD_EXTENSIONS)
    if unsupported:
        report['errors'].append(f'unsupported payload or required extensions: {", ".join(sorted(unsupported))}')

    buffers = [None] * len(arrays['buffers'])
    if binary is not None and (not buffers or 'uri' in arrays['buffers'][0]):
        report['errors'].append('BIN chunk must be referenced by a URI-less first buffer')
    for i, buffer in enumerate(arrays['buffers']):
        with capture(report, f'buffer {i}'):
            length = integer(buffer['byteLength'], 'buffer byteLength', 1)
            if 'uri' in buffer:
                data, _ = load_uri(buffer['uri'], directory)
                require(len(data) >= length, 'resource truncated below declared byteLength')
            else:
                require(i == 0 and binary is not None, 'URI-less buffer must refer to the GLB BIN chunk')
                data = binary
                require(length <= len(data) <= length + 3 and not any(data[length:]), 'BIN length or padding is invalid')
            buffers[i] = data[:length]

    views = [None] * len(arrays['bufferViews'])
    for i, view in enumerate(arrays['bufferViews']):
        with capture(report, f'bufferView {i}'):
            views[i] = read_view(view, buffers)
    accessors = [None] * len(arrays['accessors'])
    for i, accessor in enumerate(arrays['accessors']):
        with capture(report, f'accessor {i}'):
            accessors[i] = read_accessor(accessor, views)

    images = [None] * len(arrays['images'])
    for i, image in enumerate(arrays['images']):
        with capture(report, f'image {i}'):
            images[i] = check_image(image, views, directory)
    report['images'] = images
    textures = [None] * len(arrays['textures'])
    for i, texture in enumerate(arrays['textures']):
        with capture(report, f'texture {i}'):
            check_texture(texture, images, arrays['samplers'])
            textures[i] = texture
    for i, material in enumerate(arrays['materials']):
        with capture(report, f'material {i}'):
            check_material_textures(material, textures)

    for i, mesh in enumerate(arrays['meshes']):
        with capture(report, f'mesh {i}'):
            check_mesh(mesh, accessors, arrays['materials'])
    for i, skin in enumerate(arrays['skins']):
        with capture(report, f'skin {i}'):
            check_skin(skin, arrays['nodes'], accessors)
    skin_records = []
    for i, node in enumerate(arrays['nodes']):
        with capture(report, f'node {i}'):
            check_node(node)
            if 'mesh' in node:
                reference(arrays['meshes'], node['mesh'], 'node mesh')
            if 'skin' not in node:
                continue
            skin = reference(arrays['skins'], node['skin'], 'node skin')
            mesh = reference(arrays['meshes'], node['mesh'], 'node mesh')
            for j, primitive in enumerate(mesh['primitives']):
                with capture(report, f'node {i}, mesh {node["mesh"]}, primitive {j}'):
                    result = check_weights(primitive, len(skin['joints']), accessors)
                    skin_records.append({'node': i, 'primitive': j, 'skin': node['skin'], **result})
    report['skin_checks'] = skin_records

    for i, animation in enumerate(arrays['animations']):
        name = animation.get('name', i)
        with capture(report, f'animation {i} ({name})'):
            checks = [None] * len(animation['samplers'])
            used = set()
            require(checks and animation['channels'], 'animation requires samplers and channels')
            for j, sampler in enumerate(animation['samplers']):
                with capture(report, f'animation {i} ({name}) sampler {j}'):
                    checks[j] = sampler_data(sampler, accessors)
            for j, channel in enumerate(animation['channels']):
                with capture(report, f'animation {i} ({name}) channel {j}'):
                    used.add(channel['sampler'])
                    check_channel(channel, checks, arrays['nodes'], arrays['meshes'])
            unused = sorted(set(range(len(checks))) - used)
            for j in unused:
                if checks[j] is None:
                    continue
                key_count, output, multiplier = checks[j]
                expected = key_count * multiplier
                valid_count = output.count % expected == 0 if output.shape == 'SCALAR' else (
                    output.shape in {'VEC3', 'VEC4'} and output.count == expected)
                if not valid_count:
                    report['errors'].append(f'animation {i} ({name}) unused sampler {j}: invalid output type or count')
            if unused:
                report['warnings'].append(
                    f'animation {i} ({name}): {len(unused)} unused samplers have no channel to verify target type or morph count')


def validate(path):
    path = Path(path).resolve()
    result = {'file': str(path), 'weight_tolerance': WEIGHT_TOLERANCE, 'errors': [], 'warnings': []}
    with capture(result, 'GLB'):
        document, binary = read_glb(path)
        inspect_document(document, binary, path.parent, result)
    result['passed'] = not result['errors']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('glb', type=Path)
    parser.add_argument('--output', type=Path, help='write the JSON report to a new file')
    args = parser.parse_args()
    result = validate(args.glb)
    report = json.dumps(result, indent=2, ensure_ascii=True)
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(report + '\n')
    else:
        print(report)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
