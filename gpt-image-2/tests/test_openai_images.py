import base64
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('image_skill', Path(__file__).parents[1] / 'scripts/gpt_image_2.py')
skill = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(skill)


class OpenAIImageTests(unittest.TestCase):
    def test_credential_sources_and_official_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / '.env'
            env.write_text('OTHER=value\nexport OPENAI_API_KEY="hermes-test-key" # comment\n')
            with patch.object(skill, 'HERMES_ENV', env), patch.dict(os.environ, {'OPENAI_API_KEY': 'env-test-key', 'OPENAI_BASE_URL': 'http://obsolete.invalid/v1', 'HERMES_GPT_IMAGE_2_API_KEY': 'obsolete'}, clear=True):
                self.assertEqual(skill.load_hermes_model_config(), ('https://api.openai.com/v1', 'hermes-test-key'))
                env.write_text('OTHER=value\n')
                self.assertEqual(skill.load_hermes_model_config(), ('https://api.openai.com/v1', 'env-test-key'))
                env.write_text('OPENAI_API_KEY= # explicitly disabled\n')
                with self.assertRaisesRegex(RuntimeError, 'OPENAI_API_KEY is missing'):
                    skill.load_hermes_model_config()
                os.environ.pop('OPENAI_API_KEY')
                env.unlink()
                with self.assertRaisesRegex(RuntimeError, 'OPENAI_API_KEY is missing'):
                    skill.load_hermes_model_config()

    def run_image(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'source.png'
            source.write_bytes(b'input-image-bytes')
            output = Path(tmp) / 'output.webp'
            argv = [mode, '--prompt', 'test', '--out', str(output)]
            if mode == 'edit':
                argv += ['--image', str(source), '--mask', str(source), '--model', 'gpt-image-2.6-flare']
            args = skill.build_parser().parse_args(argv)
            image = b'generated-image-bytes'
            response = {'data': [{'b64_json': base64.b64encode(image).decode()}]}
            def request(req, timeout):
                self.assertEqual(req.full_url, 'https://api.openai.com/v1/images/' + ('generations' if mode == 'generate' else 'edits'))
                self.assertEqual(req.get_header('Authorization'), 'Bearer test-key')
                payload = json.loads(req.data)
                self.assertEqual(payload['model'], 'gpt-image-2.6-sunburst' if mode == 'generate' else 'gpt-image-2.6-flare')
                self.assertNotIn('response_format', payload)
                self.assertEqual(payload['output_format'], 'webp')
                if mode == 'edit':
                    self.assertTrue(payload['images'][0]['image_url'].startswith('data:image/png;base64,'))
                    self.assertEqual(payload['mask'], payload['images'][0])
                return contextlib.closing(io.BytesIO(json.dumps(response).encode()))
            stdout = io.StringIO()
            with patch.object(skill, 'load_hermes_model_config', return_value=('https://api.openai.com/v1', 'test-key')), patch.object(skill.urllib.request, 'build_opener') as build, contextlib.redirect_stdout(stdout):
                build.return_value.open.side_effect = request
                self.assertEqual(args.func(args), 0)
                self.assertIsInstance(build.call_args.args[0], skill.NoRedirect)
            self.assertEqual(output.read_bytes(), image)
            result = json.loads(stdout.getvalue())
            self.assertEqual(result['mode'], mode)
            self.assertEqual(result['model'], args.model)
            self.assertEqual(result['path'], str(output.resolve()))

    def test_generate_request_and_saved_output(self):
        self.run_image('generate')

    def test_edit_mask_request_and_saved_output(self):
        self.run_image('edit')


if __name__ == '__main__':
    unittest.main()
