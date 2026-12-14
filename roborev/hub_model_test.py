"""Run with python3 -m unittest discover -s roborev -p hub_model_test.py."""

from contextlib import redirect_stderr
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import hub_model


class ModelSwitchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = Path(tmp.name) / "roborev-hub.env"
        self.patch = patch.object(hub_model, "ENV_FILE", self.env)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_show_defaults_without_file(self):
        with patch("builtins.print") as out:
            hub_model.show(None)
        printed = "".join(call.args[0] for call in out.call_args_list)
        self.assertIn(hub_model.DEFAULTS['ROBOREV_HUB_MODEL'], printed)
        self.assertIn("absent; defaults in use", printed)

    def test_env_file_overrides_only_what_it_sets(self):
        self.env.write_text("ROBOREV_HUB_MODEL=qwen3.8-flash\nJUNK=ignore\n")
        values = hub_model.current()
        self.assertEqual(values["ROBOREV_HUB_MODEL"], "qwen3.8-flash")
        self.assertEqual(values["ROBOREV_HUB_GATEWAY"], hub_model.DEFAULTS['ROBOREV_HUB_GATEWAY'])
        self.assertNotIn("JUNK", values)

    def test_write_env_keeps_two_keys_and_stays_readable(self):
        hub_model.write_env({"ROBOREV_HUB_GATEWAY": "https://g.example/v1/chat/completions",
                             "ROBOREV_HUB_MODEL": "glm-5.3"})
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o644)
        values = hub_model.current()
        self.assertEqual(values["ROBOREV_HUB_MODEL"], "glm-5.3")
        self.assertEqual(values["ROBOREV_HUB_GATEWAY"], "https://g.example/v1/chat/completions")

    def test_gateway_base_strips_chat_path(self):
        self.assertEqual(hub_model.gateway_base("https://x.example/v1/chat/completions"),
                         "https://x.example/v1")
        self.assertEqual(hub_model.gateway_base("https://x.example/v1/"), "https://x.example/v1")

    def test_set_rejects_names_outside_the_gateway(self):
        err = io.StringIO()
        with (patch.object(hub_model, "list_models", lambda url: ["opencode-go/qwen3.8-flash"]),
              patch.object(hub_model, "restart_daemon"),
              redirect_stderr(err)):
            with self.assertRaises(SystemExit):
                hub_model.do_set(FakeArgs(model="nope", gateway="https://g/v1/chat/completions",
                                          opencode=False, use_listed_id=False))
        self.assertIn("not offered", err.getvalue())
        self.assertFalse(self.env.exists())

    def test_set_stores_and_probes_the_exact_string(self):
        seen = []

        def fake_probe(chat_url, model):
            seen.append((chat_url, model))
            return '{"verdict":"pass"}'

        with (patch.object(hub_model, "list_models", lambda url: ["opencode-go/qwen3.8-flash"]),
              patch.object(hub_model, "probe", fake_probe),
              patch.object(hub_model, "restart_daemon"),
              patch("builtins.print")):
            hub_model.do_set(FakeArgs(model="qwen3.8-flash",
                                      gateway="https://g.example/v1/chat/completions",
                                      opencode=False, use_listed_id=False))
        self.assertEqual(seen, [("https://g.example/v1/chat/completions", "qwen3.8-flash")])
        self.assertEqual(hub_model.current()["ROBOREV_HUB_MODEL"], "qwen3.8-flash")

    def test_use_listed_id_stores_the_gateway_id(self):
        with (patch.object(hub_model, "list_models", lambda url: ["opencode-go/qwen3.8-flash"]),
              patch.object(hub_model, "probe", return_value="{}"),
              patch.object(hub_model, "restart_daemon"),
              patch("builtins.print")):
            hub_model.do_set(FakeArgs(model="qwen3.8-flash",
                                      gateway="https://g.example/v1/chat/completions",
                                      opencode=False, use_listed_id=True))
        self.assertEqual(hub_model.current()["ROBOREV_HUB_MODEL"], "opencode-go/qwen3.8-flash")

    def test_probe_rejects_a_model_that_cannot_answer_json(self):
        answers = [
            {"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]},
            {"choices": [{"finish_reason": "stop", "message": {"content": "not json"}}]},
            {"choices": [{"finish_reason": "stop", "message": {"content": "[1, 2]"}}]},
        ]
        for answer in answers:
            with patch.object(hub_model, "fetch", return_value=answer):
                with self.assertRaises(SystemExit), patch("builtins.print"):
                    hub_model.probe("https://g/v1/chat/completions", "m")

    def test_opencode_gateway_names_this_vm(self):
        with (patch.object(hub_model, "fetch", return_value={"name": "roborev-sthala"}),
              patch("builtins.print")):
            self.assertEqual(hub_model.opencode_gateway(),
                             "https://opencode-go-roborev-sthala.int.exe.xyz/v1/chat/completions")
        with patch.object(hub_model, "fetch", return_value={"name": "../etc"}):
            with self.assertRaises(SystemExit), patch("builtins.print"):
                hub_model.opencode_gateway()

    def test_model_list_failure_does_not_block_a_probe(self):
        with (patch.object(hub_model, "list_models", side_effect=OSError("refused")),
              patch.object(hub_model, "probe", return_value="{}") as probe,
              patch.object(hub_model, "restart_daemon"),
              patch("builtins.print")):
            hub_model.do_set(FakeArgs(model="anything", gateway="https://g/v1/chat/completions",
                                      opencode=False, use_listed_id=False))
        self.assertEqual(probe.call_args.args[1], "anything")


class FakeArgs:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


if __name__ == "__main__":
    unittest.main()
