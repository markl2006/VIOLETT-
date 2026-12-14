"""Regression fixtures for GLB data checks. No source character assets needed."""

import base64
import json
from pathlib import Path
import struct
import tempfile
import unittest

from validate_glb import validate


PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jS2AAAAAASUVORK5CYII=')


class Fixture:
    def __init__(self):
        self.data = bytearray()
        self.views = []
        self.accessors = []
        position = self.accessor('9f', [0, 0, 0, 1, 0, 0, 0, 1, 0], 5126, 'VEC3', 3)
        joints_a = self.accessor('12B', [0, 0, 0, 0] * 3, 5121, 'VEC4', 3)
        weights_a = self.accessor('12B', [153, 0, 0, 0] * 3, 5121, 'VEC4', 3, normalized=True)
        joints_b = self.accessor('12B', [1, 0, 0, 0] * 3, 5121, 'VEC4', 3)
        weights_b = self.accessor('12B', [102, 0, 0, 0] * 3, 5121, 'VEC4', 3, normalized=True)
        indices = self.accessor('3B', [0, 1, 2], 5121, 'SCALAR', 3)
        delta = self.accessor('9f', [0] * 9, 5126, 'VEC3', 3)
        self.timestamps = self.accessor('2f', [0, 1], 5126, 'SCALAR', 2)
        self.translation = self.accessor('6f', [0, 0, 0, 0, 0, 1], 5126, 'VEC3', 2)
        self.morph_cubic = self.accessor('12f', [0, 0, 0.25, 0.5, 0, 0, 0, 0, 1, 0.9, 0, 0],
                                        5126, 'SCALAR', 12)
        self.joints_b = joints_b
        self.weights_b = weights_b
        self.indices = indices
        primitive = {'attributes': {'POSITION': position, 'JOINTS_0': joints_a, 'WEIGHTS_0': weights_a,
                                    'JOINTS_1': joints_b, 'WEIGHTS_1': weights_b},
                     'indices': indices, 'material': 0, 'targets': [{'POSITION': delta}, {'POSITION': delta}]}
        self.image = {'bufferView': self.view(PNG), 'mimeType': 'image/png'}
        clip = {'name': 'fixture', 'samplers': [{'input': self.timestamps, 'output': self.translation},
                                               {'input': self.timestamps, 'output': self.morph_cubic,
                                                'interpolation': 'CUBICSPLINE'}],
                'channels': [{'sampler': 0, 'target': {'node': 1, 'path': 'translation'}},
                             {'sampler': 1, 'target': {'node': 0, 'path': 'weights'}}]}
        self.document = {'asset': {'version': '2.0'}, 'bufferViews': self.views, 'accessors': self.accessors,
                         'scenes': [{'nodes': [0, 1]}], 'scene': 0,
                         'nodes': [{'mesh': 0, 'skin': 0}, {'children': [2]}, {}],
                         'skins': [{'joints': [1, 2]}], 'meshes': [{'primitives': [primitive]}],
                         'animations': [clip], 'images': [self.image], 'textures': [{'source': 0}],
                         'materials': [{'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}}}]}

    def view(self, contents, **properties):
        self.data.extend(b'\0' * (-len(self.data) % 4))
        self.views.append({'buffer': 0, 'byteOffset': len(self.data), 'byteLength': len(contents), **properties})
        self.data.extend(contents)
        return len(self.views) - 1

    def accessor(self, fmt, values, component, shape, count, **properties):
        view = self.view(struct.pack('<' + fmt, *values))
        self.accessors.append({'bufferView': view, 'componentType': component, 'type': shape, 'count': count,
                               **properties})
        return len(self.accessors) - 1

    def offset(self, accessor):
        return self.views[self.accessors[accessor]['bufferView']]['byteOffset']

    def write(self, path):
        self.document['buffers'] = [{'byteLength': len(self.data)}]
        payload = json.dumps(self.document, separators=(',', ':')).encode('utf-8')
        payload += b' ' * (-len(payload) % 4)
        binary = self.data + b'\0' * (-len(self.data) % 4)
        path.write_bytes(struct.pack('<4sII', b'glTF', 2, len(payload) + len(binary) + 28)
                         + struct.pack('<I4s', len(payload), b'JSON') + payload
                         + struct.pack('<I4s', len(binary), b'BIN\0') + binary)


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'fixture.glb'
        self.fixture = Fixture()

    def review(self):
        self.fixture.write(self.path)
        return validate(self.path)

    def assert_error(self, expected):
        result = self.review()
        self.assertFalse(result['passed'], result)
        self.assertIn(expected, '\n'.join(result['errors']))

    def test_cubic_morph_with_two_targets_and_quantized_skin_sets_passes(self):
        result = self.review()
        self.assertTrue(result['passed'], result['errors'])
        self.assertEqual(result['skin_checks'][0]['weight_sets'], 2)

    def test_rejects_short_linear_output(self):
        self.fixture.accessors[self.fixture.translation]['count'] = 1
        self.assert_error('translation output count 1, expected 2')

    def test_rejects_cubic_output_missing_second_morph_weight(self):
        self.fixture.accessors[self.fixture.morph_cubic]['count'] = 6
        self.assert_error('weights output count 6, expected 12')

    def test_rejects_duplicate_or_nonfinite_timestamps(self):
        for later in (0, float('nan'), float('inf')):
            with self.subTest(later=later):
                struct.pack_into('<f', self.fixture.data, self.fixture.offset(self.fixture.timestamps) + 4, later)
                self.assert_error('timestamps must be finite, nonnegative and strictly increasing')

    def test_rejects_out_of_range_joint_with_zero_weight(self):
        self.fixture.data[self.fixture.offset(self.fixture.joints_b) + 1] = 2
        self.assert_error('1 vertices with out-of-range joint indices')

    def test_rejects_weight_sum_across_sets(self):
        self.fixture.data[self.fixture.offset(self.fixture.weights_b)] = 127
        self.assert_error('1 with non-normalized sums')

    def test_rejects_quantized_short_weights_off_by_one_unit(self):
        attributes = self.fixture.document['meshes'][0]['primitives'][0]['attributes']
        attributes['WEIGHTS_1'] = self.fixture.accessor(
            '12H', [26213, 0, 0, 0] * 3, 5123, 'VEC4', 3, normalized=True)
        self.assert_error('3 with non-normalized sums')

    def test_rejects_binary_accessor_spilling_past_view(self):
        self.fixture.accessors[self.fixture.translation]['count'] = 3
        self.assert_error('accessor exceeds buffer view byteLength')

    def test_rejects_invalid_binary_length(self):
        self.fixture.write(self.path)
        self.path.write_bytes(self.path.read_bytes()[:-8])
        result = validate(self.path)
        self.assertFalse(result['passed'])
        self.assertIn('invalid GLB magic, version or total length', result['errors'][0])

    def test_rejects_geometry_index_outside_vertex_count(self):
        self.fixture.data[self.fixture.offset(self.fixture.indices) + 2] = 3
        self.assert_error('index exceeds POSITION count')

    def test_sparse_timestamps_with_zero_base_pass(self):
        accessor = self.fixture.accessors[self.fixture.timestamps]
        del accessor['bufferView']
        accessor['sparse'] = {'count': 1,
                              'indices': {'bufferView': self.fixture.view(b'\x01'), 'componentType': 5121},
                              'values': {'bufferView': self.fixture.view(struct.pack('<f', 1))}}
        result = self.review()
        self.assertTrue(result['passed'], result['errors'])

    def test_rejects_sparse_index_outside_accessor_count(self):
        self.fixture.accessors[self.fixture.timestamps]['sparse'] = {
            'count': 1, 'indices': {'bufferView': self.fixture.view(b'\x02'), 'componentType': 5121},
            'values': {'bufferView': self.fixture.view(struct.pack('<f', 1))}}
        self.assert_error('sparse indices must be strictly increasing and within accessor count')

    def test_missing_and_present_local_texture(self):
        self.fixture.image.clear()
        self.fixture.image['uri'] = 'tex%20atlas.png'
        self.assert_error('missing resource tex%20atlas.png')
        self.path.with_name('tex atlas.png').write_bytes(PNG)
        result = self.review()
        self.assertTrue(result['passed'], result['errors'])

    def test_unlinked_legacy_sampler_checks_data_and_warns(self):
        animation = self.fixture.document['animations'][0]
        animation['samplers'].append({'input': self.fixture.timestamps, 'output': self.fixture.translation})
        result = self.review()
        self.assertTrue(result['passed'], result['errors'])
        self.assertIn('1 unused samplers', result['warnings'][0])
        animation['samplers'][-1]['output'] = self.fixture.accessor('3f', [0, 0, 1], 5126, 'VEC3', 1)
        self.assert_error('unused sampler 2: invalid output type or count')


if __name__ == '__main__':
    unittest.main()
