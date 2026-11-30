"""Accumulate each overlapping generation's contribution without retaining chat content."""


class SharedContextReading:
    # Accessed synchronously on the event loop. Entries exist only during streaming.
    _groups = {}

    def __init__(self):
        self.group = None
        self._scope = None
        self.identity = object()
        self.contributions = {}
        self.last_shared = 0

    def _observe(self, peer, tokens):
        previous = self.contributions.get(peer.identity, 0)
        if tokens > previous:
            self.contributions[peer.identity] = tokens
            self.last_shared += tokens - previous

    def update(self, user_id, chat_id, model, usage):
        if not (user_id and chat_id and isinstance(model, str) and model.startswith("local/")
                and usage.get("context_window") and usage.get("total_tokens", 0) > 0):
            return
        key = (user_id, model)
        if self.group != key:
            self.close()
            if self._scope != key:
                self.contributions.clear()
                self.last_shared = 0
            self._scope = key
            self.group = key
        streams = self._groups.setdefault(key, {})
        streams[self] = (chat_id, usage["total_tokens"])
        for peer, (chat, tokens) in streams.items():
            if chat != chat_id:
                self._observe(peer, tokens)
                peer._observe(self, usage["total_tokens"])

    def close(self):
        if self.group is not None:
            streams = self._groups[self.group]
            streams.pop(self)
            if not streams:
                del self._groups[self.group]
            self.group = None
