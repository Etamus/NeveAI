"""Measure peak simultaneous context use per reply, not lifetime token throughput."""


class SharedContextReading:
    # Accessed synchronously on the event loop. Entries exist only during streaming.
    _groups = {}

    def __init__(self):
        self.group = None
        self._scope = None
        self.peak = 0

    def update(self, user_id, chat_id, model, usage):
        if not (user_id and chat_id and isinstance(model, str) and model.startswith("local/")
                and usage.get("context_window") and usage.get("total_tokens", 0) > 0):
            return
        cap = usage["context_window"]
        own = usage["total_tokens"]
        if own > cap:
            return
        key = (user_id, model, cap)
        if self.group != key:
            self.close()
            if self._scope != key:
                self.peak = 0
            self._scope = key
            self.group = key
        streams = self._groups.setdefault(key, {})
        streams[self] = (chat_id, own)
        by_chat = {}
        total = 0
        for chat, tokens in streams.values():
            by_chat[chat] = by_chat.get(chat, 0) + tokens
            total += tokens
        for reply, (chat, tokens) in streams.items():
            simultaneous = tokens + total - by_chat[chat]
            reply.peak = max(reply.peak, simultaneous if simultaneous <= cap else tokens)

    def close(self):
        if self.group is not None:
            streams = self._groups[self.group]
            streams.pop(self, None)
            if not streams:
                del self._groups[self.group]
            self.group = None
