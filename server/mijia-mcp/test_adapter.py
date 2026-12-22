"""Offline tests for the deployed adapter. No Xiaomi account or network needed."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class ToolError(Exception):
    pass


class LoginError(Exception):
    pass


class StubAPI:
    pass


class Registry:
    def __init__(self, *args, **kwargs):
        self.tools = {}

    def tool(self, fn):
        self.tools[fn.__name__] = fn


TOOLS = ("list_homes", "list_devices", "list_scenes", "get_device_spec",
         "get_device_properties", "set_device_property", "run_device_action",
         "run_scene", "get_statistics")


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.upstream = SimpleNamespace(_api=object())
        for name in TOOLS:
            fn = Mock()
            fn.__name__ = name
            setattr(self.upstream, name, fn)
        modules = {
            "fastmcp": SimpleNamespace(FastMCP=Registry),
            "fastmcp.exceptions": SimpleNamespace(ToolError=ToolError),
            "mijiaAPI": SimpleNamespace(mcp_server=self.upstream, mijiaAPI=StubAPI,
                                       LoginError=LoginError),
            "mijiaAPI.errors": SimpleNamespace(APIError=type("APIError", (Exception,), {})),
        }
        spec = importlib.util.spec_from_file_location("adapter", Path(__file__).with_name("server.py"))
        self.adapter = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(self.adapter)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.adapter.native = Path(temp.name) / "native.json"
        self.adapter.legacy = Path(temp.name) / "auth.json"
        self.tools = self.adapter.server.tools

    def test_tool_scope(self):
        self.assertEqual(set(self.tools), set(TOOLS))

    def test_lists_only_return_selected_fields(self):
        for name, expected in [
            ("list_homes", {"id": 1, "roomlist": [{"name": "test"}]}),
            ("list_devices", {"did": "test", "isOnline": True}),
            ("list_scenes", {"scene_id": 1}),
        ]:
            with self.subTest(name=name):
                raw = dict(expected, token="private", uid="private", latitude=17, localip="private")
                if name == "list_homes":
                    raw["roomlist"] = [{"name": "test", "extra": "private"}]
                getattr(self.upstream, name).return_value = json.dumps([raw])
                self.assertEqual(json.loads(self.tools[name]()), [expected])

    def test_spec_requires_miot_urn(self):
        fn = self.tools["get_device_spec"]
        for spec in ("../invalid", "urn:miot-spec-v2:../invalid", "https://invalid.example"):
            with self.assertRaises(ToolError):
                fn(spec_type=spec)
        self.upstream.get_device_spec.assert_not_called()
        fn("urn:miot-spec-v2:device:light:0000A001:demo:1")
        self.upstream.get_device_spec.assert_called_once()

    def test_native_replaces_cached_legacy(self):
        self.upstream._api = object.__new__(self.adapter.XiaomiIO)
        self.adapter.native.touch()
        self.adapter.mijiaAPI = Mock()
        self.adapter.ensure_api()
        self.adapter.ensure_api()
        self.adapter.mijiaAPI.assert_called_once_with(self.adapter.native)
        self.assertIs(self.upstream._api, self.adapter.mijiaAPI.return_value)

    def test_native_failure_never_retries_legacy_or_discloses_error(self):
        self.upstream._api = None
        self.adapter.native.touch()
        self.adapter.mijiaAPI = Mock(side_effect=LoginError("private"))
        with patch.object(self.adapter, "XiaomiIO") as legacy:
            with self.assertRaises(ToolError) as error:
                self.tools["list_devices"]()
            legacy.assert_not_called()
        self.assertNotIn("private", str(error.exception))
        self.upstream.list_devices.assert_not_called()

    def test_uncertain_write_is_not_retried(self):
        self.upstream.run_scene.side_effect = TimeoutError("private")
        with self.assertRaises(ToolError) as error:
            self.tools["run_scene"]("dummy")
        self.upstream.run_scene.assert_called_once()
        self.assertNotIn("private", str(error.exception))
