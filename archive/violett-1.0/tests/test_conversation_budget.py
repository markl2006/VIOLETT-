import sys
from types import SimpleNamespace

import pytest

from violett import conversation_budget as budget
from violett.inference_variants import ConversationContextTooLong


def turn(role, content):
    return {"role": role, "content": content}


SYSTEM = turn("system", "You are Violett.")
PRIOR = [turn("user", "Choose a color."), turn("assistant", "Lilac.")]
LATEST = turn("user", "And a fabric?")
FULL = [SYSTEM, *PRIOR, LATEST]


@pytest.mark.parametrize("name", ["chat_template.default", "chat_template.alternate"])
def test_gguf_prompt_budget_includes_template_and_generation_header(monkeypatch, name):
    # The tiny tokenizer gives Unicode characters one token per UTF-8 byte.
    def render(messages):
        return "☀" + "".join(f'[{m["role"]}]{m["content"]}' for m in messages) + "[assistant]"

    def gguf_formatter(template, eos, bos):
        assert template == "active gguf template" and eos == "<end>" and bos == ""
        return lambda messages: SimpleNamespace(prompt=render(messages), added_special=True)

    monkeypatch.setattr(budget, "_gguf_formatter", gguf_formatter)
    def tokenize(data, *, special, add_bos):
        assert special and not add_bos
        return list(data)

    # The raw text fits easily, but the whole formatted prompt misses by one token.
    capacity = len(render(FULL).encode("utf-8")) + 10
    key = "tokenizer.chat_template" if name == "chat_template.default" else "tokenizer." + name
    model = SimpleNamespace(
        n_ctx=lambda: capacity, chat_format=name, metadata={key: "active gguf template"}, tokenize=tokenize,
        _model=SimpleNamespace(token_get_text=lambda i: "<end>"), token_eos=lambda: 2, token_bos=lambda: -1,
    )
    assert budget.fit_local_turn(model, FULL, 10) == FULL
    assert budget.fit_local_turn(model, FULL, 11) == [SYSTEM, LATEST]


def test_stock_formatter_respects_its_bos_flag(monkeypatch):
    calls = []
    def tokenize(data, *, add_bos, special):
        calls.append((data, add_bos, special))
        return [99, *data]

    formats = SimpleNamespace(format_llama3=lambda **_: SimpleNamespace(prompt="actual template", added_special=False))
    monkeypatch.setitem(sys.modules, "llama_cpp", SimpleNamespace(llama_chat_format=formats))
    model = SimpleNamespace(n_ctx=lambda: 64, chat_format="llama-3", tokenize=tokenize)
    assert budget.fit_local_turn(model, FULL, 4) == FULL
    assert calls == [(b"actual template", True, True)]


def test_custom_handler_uses_conservative_multibyte_fallback():
    model = SimpleNamespace(n_ctx=lambda: 120, chat_handler=object(), chat_format="chatml",
                            tokenize=lambda *args: pytest.fail("Unknown handler has no matching formatter"))
    request = turn("user", "🌷" * 10)
    assert budget.fit_local_turn(model, [SYSTEM, *PRIOR, request], 4) == [SYSTEM, request]
    with pytest.raises(ConversationContextTooLong):
        budget.fit_local_turn(model, [SYSTEM, request], 30)


def test_test_double_without_native_api_obeys_hub_context_limit():
    dummy = SimpleNamespace()
    assert budget.fit_local_turn(dummy, FULL, 256) == FULL
    with pytest.raises(ConversationContextTooLong):
        budget.fit_local_turn(dummy, [turn("user", "b" * 4096)], 256)


def test_no_input_budget_fails_before_tokenizing():
    with pytest.raises(ConversationContextTooLong, match="output reservation"):
        budget.fit_local_turn(SimpleNamespace(n_ctx=lambda: 16), FULL, 16)
