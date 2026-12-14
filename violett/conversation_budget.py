"""Size local dialogue with the same prompt format and tokenizer used for generation."""

from functools import lru_cache

from violett.inference_variants import ConversationContextTooLong, fit_conversation_messages


@lru_cache(maxsize=4)
def _gguf_formatter(template, eos, bos):
    from llama_cpp.llama_chat_format import Jinja2ChatFormatter

    # Cache only the compiled model template. Conversation text is never cached here.
    return Jinja2ChatFormatter(template=template, eos_token=eos, bos_token=bos)


def _formatter_for(model):
    name = getattr(model, "chat_format", None)
    if not isinstance(name, str) or getattr(model, "chat_handler", None) is not None:
        return None
    if name.startswith("chat_template."):
        key = "tokenizer.chat_template" if name == "chat_template.default" else "tokenizer." + name
        template = getattr(model, "metadata", {}).get(key)
        token_text = getattr(getattr(model, "_model", None), "token_get_text", None)
        if isinstance(template, str) and callable(token_text):
            # llama-cpp uses the vocabulary token text, including special-token spellings.
            def marker(token_id):
                return "" if token_id == -1 else token_text(token_id)

            return _gguf_formatter(template, marker(model.token_eos()), marker(model.token_bos()))
    else:
        # These are llama-cpp's own formatters for its built-in GGUF format guesses.
        builtins = {
            "chatml": "format_chatml",
            "llama-3": "format_llama3",
            "llama-2": "format_llama2",
            "mistral-instruct": "format_mistral_instruct",
        }
        if name in builtins:
            from llama_cpp import llama_chat_format

            return getattr(llama_chat_format, builtins[name])
    return None


def fit_local_turn(model, messages, reserve_tokens):
    """Leave room for the requested output and pass complete, budgeted history to the model."""
    context = getattr(model, "n_ctx", None)
    capacity = context() if callable(context) else context
    if not isinstance(capacity, int):
        capacity = 4096  # Same context configured by the hub for both local models.
    if reserve_tokens < 0:
        raise ValueError("The output token reservation must be nonnegative.")
    if reserve_tokens >= capacity:
        raise ConversationContextTooLong("The output reservation leaves no space for the conversation.")

    tokenize = getattr(model, "tokenize", None)
    formatter = _formatter_for(model) if callable(tokenize) else None

    def count(turns):
        if formatter is not None:
            formatted = formatter(messages=turns)
            return len(tokenize(formatted.prompt.encode("utf-8"), add_bos=not formatted.added_special, special=True))
        # For lightweight model doubles or an unknown handler, allow a token per
        # UTF-8 byte plus room for role markers, separators and the assistant header.
        return 16 + sum(16 + len(turn["content"].encode("utf-8")) for turn in turns)

    return fit_conversation_messages(messages, token_count=count, max_input_tokens=capacity - reserve_tokens)
