import json
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestToolExecutorSecurityAndDocs:
    def test_path_traversal_blocked(self, tmp_path):
        from core.ai.tools import ToolExecutor

        proj = tmp_path / "proj"
        proj.mkdir()
        outside = tmp_path / "secret.py"
        outside.write_text("SECRET = 1", encoding="utf-8")

        ex = ToolExecutor()
        ex.set_project_path(str(proj))

        for res_str in (
            ex.execute("read_script", {"script_path": "../secret.py"}),
            ex.execute("write_script", {"script_path": "../evil.py", "content": "x=1"}),
            ex.execute("edit_script", {"script_path": "../secret.py", "old_text": "1", "new_text": "2"}),
            ex.execute("read_scene", {"scene_path": str(outside)}),
        ):
            data = json.loads(res_str)
            assert "error" in data
            assert "outside project" in data["error"]

        assert not (tmp_path / "evil.py").exists()

    def test_get_api_docs_tool(self):
        from core.ai.tools import ToolExecutor

        ex = ToolExecutor()
        res = json.loads(ex.execute("get_api_docs", {"topic": "physics"}))
        assert res["topic"] == "physics"
        assert "Rigidbody2D" in res["docs"]

    def test_scene_mutator_delegation(self):
        from core.ai.tools import ToolExecutor

        calls = []

        def mutator(op, payload):
            calls.append((op, payload))
            return {"success": True, "op": op}

        ex = ToolExecutor()
        ex.set_scene_mutator(mutator)

        r1 = json.loads(ex.execute("create_entity", {"entity_name": "Hero", "components": {}}))
        r2 = json.loads(ex.execute("add_component_to_entity", {
            "entity_name": "Hero", "component_name": "Rigidbody2D", "component_data": {}
        }))
        r3 = json.loads(ex.execute("modify_component", {
            "entity_name": "Hero", "component_name": "Transform", "property_updates": {"x": 10}
        }))

        assert r1["success"] and r2["success"] and r3["success"]
        assert [c[0] for c in calls] == ["create_entity", "add_component", "modify_component"]


class TestContextBuilderCaching:
    def test_ignores_venv_and_caches_structure(self, tmp_path):
        from core.ai.context_builder import ContextBuilder

        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "player.py").write_text("class Player: pass", encoding="utf-8")
        (tmp_path / ".venv" / "lib").mkdir(parents=True)
        (tmp_path / ".venv" / "lib" / "ignored.py").write_text("x = 1", encoding="utf-8")
        (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
        (tmp_path / "node_modules" / "pkg" / "ignored2.py").write_text("x = 2", encoding="utf-8")

        cb = ContextBuilder()
        cb.set_project_path(str(tmp_path))

        first = cb._scan_project_structure()
        assert "scripts/player.py" in first
        assert "ignored.py" not in first
        assert "ignored2.py" not in first

        # Add a new script; cached result should persist until invalidated
        (tmp_path / "scripts" / "enemy.py").write_text("class Enemy: pass", encoding="utf-8")
        second = cb._scan_project_structure()
        assert "enemy.py" not in second

        cb.invalidate_cache()
        third = cb._scan_project_structure()
        assert "scripts/enemy.py" in third


class TestProviderToolCallingAndConversion:
    def test_all_openai_compatible_providers_support_tools(self):
        from core.ai.providers.openai_provider import OpenAIProvider
        from core.ai.providers.openrouter_provider import OpenRouterProvider
        from core.ai.providers.deepseek_provider import DeepSeekProvider
        from core.ai.providers.nvidia_provider import NvidiaProvider
        from core.ai.providers.local_provider import LocalLLMProvider
        from core.ai.providers.google_provider import GoogleProvider
        from core.ai.providers.anthropic_provider import AnthropicProvider

        for cls in (
            OpenAIProvider, OpenRouterProvider, DeepSeekProvider,
            NvidiaProvider, LocalLLMProvider, GoogleProvider, AnthropicProvider,
        ):
            assert hasattr(cls, "chat_with_tools"), f"{cls.__name__} missing chat_with_tools"

    def test_google_provider_tool_conversion(self):
        from core.ai.providers.google_provider import GoogleProvider
        from core.ai.tools import ENGINE_TOOLS

        gp = GoogleProvider(api_key="k")
        g_tools = gp._convert_tools(ENGINE_TOOLS[:1])
        assert g_tools and "functionDeclarations" in g_tools[0]
        assert g_tools[0]["functionDeclarations"][0]["name"] == ENGINE_TOOLS[0]["function"]["name"]

        body = gp._convert_messages([
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "list_entities", "arguments": "{}"}}
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": '{"entities": []}'},
        ])
        assert body["system_instruction"]["parts"][0]["text"] == "sys"
        assert body["contents"][1]["parts"][0]["functionCall"]["name"] == "list_entities"
        assert body["contents"][2]["parts"][0]["functionResponse"]["name"] == "list_entities"

    def test_anthropic_provider_tool_conversion(self):
        from core.ai.providers.anthropic_provider import AnthropicProvider
        from core.ai.tools import ENGINE_TOOLS

        ap = AnthropicProvider(api_key="k")
        a_tools = ap._convert_tools(ENGINE_TOOLS[:1])
        assert a_tools and "input_schema" in a_tools[0]

        msgs, sys_prompt = ap._convert_messages([
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "list_entities", "arguments": "{}"}}
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": '{"entities": []}'},
        ])
        assert sys_prompt == "sys"
        assert msgs[1]["content"][0]["type"] == "tool_use"
        assert msgs[2]["content"][0]["type"] == "tool_result"


class TestChatManagerUpgrades:
    def test_compact_prompt_and_include_context_flag(self, tmp_path):
        from core.ai.api_index import get_compact_api_reference, get_engine_api_reference
        from core.ai.chat_manager import ChatManager

        assert len(get_compact_api_reference()) < len(get_engine_api_reference())

        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "unique_marker_script.py").write_text("pass", encoding="utf-8")

        cm = ChatManager()
        cm.set_project_path(str(tmp_path))

        msgs_with_ctx = cm._build_messages(include_context=True)
        msgs_no_ctx = cm._build_messages(include_context=False)

        assert "unique_marker_script.py" in msgs_with_ctx[0]["content"]
        assert "unique_marker_script.py" not in msgs_no_ctx[0]["content"]

    def test_tool_memory_and_cancellation(self, tmp_path):
        from core.ai.chat_manager import ChatManager
        from core.ai.providers.base import AIProvider

        class FakeToolProvider(AIProvider):
            def __init__(self):
                self.calls = 0

            def chat(self, messages, **kwargs):
                return "ok"

            def chat_with_tools(self, messages, tools, **kwargs):
                return {"content": "ok", "tool_calls": None, "finish_reason": "stop"}

            def chat_stream(self, messages, tools=None, cancel_event=None, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    tc = [{"id": "t1", "type": "function", "function": {
                        "name": "write_script",
                        "arguments": json.dumps({"script_path": "scripts/a.py", "content": "x = 1"})
                    }}]
                    yield f"\n__TOOL_CALLS__{json.dumps(tc)}"
                elif self.calls == 2:
                    yield "Done writing script."
                else:
                    yield "partial"
                    if cancel_event:
                        cancel_event.set()
                    yield "never"

            def is_available(self):
                return True

            def model_name(self):
                return "fake"

        cm = ChatManager()
        cm.set_project_path(str(tmp_path))
        cm.set_provider(FakeToolProvider())

        out = cm.send_message_stream("create a.py")
        assert "Done writing script." in out

        # Second turn should include tool summary in history
        next_msgs = cm._build_messages(include_context=False)
        assistant_hist = [m for m in next_msgs if m["role"] == "assistant"][0]["content"]
        assert "write_script(scripts/a.py)" in assistant_hist

        # Cancellation stops stream early
        cancel = threading.Event()
        res = cm.send_message_stream("another", cancel_event=cancel)
        assert res == "partial"


class TestChatDockMarkdownAndStreaming:
    @pytest.fixture
    def qapp(self):
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        return app

    def test_markdown_preserves_snake_case(self):
        from editor.ui.chat_dock import _markdown_to_html, _format_inline_markdown

        html = _markdown_to_html("Use on_collision_enter and velocity_x with _italic_ text and `my_var_name`.")
        assert "on_collision_enter" in html
        assert "velocity_x" in html
        assert "my_var_name" in html
        assert "<i>italic</i>" in html

        cell = _format_inline_markdown("get_component and `some_func`")
        assert "get_component" in cell
        assert "some_func" in cell

    def test_incremental_streaming_reuses_single_label(self, qapp):
        from editor.ui.chat_dock import ChatMessageWidget

        w = ChatMessageWidget("assistant", "...", prompt_index=1)
        w.update_streaming_text("Hello ")
        lbl1 = w._stream_label
        assert lbl1 is not None
        w.update_streaming_text("Hello world")
        assert w._stream_label is lbl1
        assert lbl1.text() == "Hello world"

        w.update_content("Done:\n```python\nx = 1\n```")
        assert w._stream_label is None
        w.deleteLater()

    def test_script_editor_reloads_on_ai_edit(self, qapp, tmp_path):
        from core.ai.tools import ToolExecutor
        from editor.ui.code_editor import ScriptEditorWidget

        script = tmp_path / "scripts" / "player.py"
        script.parent.mkdir()
        script.write_text("speed = 100\n", encoding="utf-8")

        se = ScriptEditorWidget()
        se.open_file(str(script))
        assert "speed = 100" in se._current_editor().toPlainText()

        ex = ToolExecutor()
        ex.set_project_path(str(tmp_path))
        ex.set_script_modified_callback(se.reload_file_if_open)

        res = json.loads(ex.execute("edit_script", {
            "script_path": "scripts/player.py",
            "old_text": "speed = 100",
            "new_text": "speed = 250",
        }))
        assert res["success"] is True
        assert "speed = 250" in se._current_editor().toPlainText()
        se.deleteLater()
