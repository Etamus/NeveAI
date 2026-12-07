"""Short-lived strict-read OCR cache. Neither document paths nor plaintext are retained."""

import hashlib
import hmac
import json
import os
from collections import OrderedDict
from threading import Lock
from time import monotonic


def _version(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns, stat.st_mtime_ns


class PdfReadCache:
    def __init__(self, *, entries=4, max_bytes=4 * 1024 * 1024, ttl=120, clock=monotonic):
        self.entries, self.max_bytes, self.ttl, self.clock = entries, max_bytes, ttl, clock
        self._secret = os.urandom(32)
        self._lock = Lock()
        self._items = OrderedDict()

    def _scope(self, path):
        name = os.fsencode(os.path.normcase(os.path.abspath(path)))
        return hmac.digest(self._secret, name, "sha256")

    def discard(self, path):
        with self._lock:
            self._items.pop(self._scope(path), None)

    def _prune(self):
        now = self.clock()
        for scope, (expires, _) in list(self._items.items()):
            if expires <= now:
                del self._items[scope]

    def read(self, path, stat, data, all_images, extract):
        # Callers have already opened and read the authorized original. Its bytes
        # are required to rederive the key; the cache never stores that key/hash.
        scope = self._scope(path)

        def content_key():
            stamp = repr((_version(stat), bool(all_images))).encode("ascii")
            return hmac.digest(self._secret, scope + stamp + hashlib.sha256(data).digest(), "sha256")

        with self._lock:
            self._prune()
            item = self._items.get(scope)
            if item:
                self._items.move_to_end(scope)
        if item:
            from cryptography.exceptions import InvalidTag
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            blob = item[1]
            try:
                return json.loads(AESGCM(content_key()).decrypt(blob[:12], blob[12:], scope))
            except InvalidTag:  # Same path, different contents, identity or options.
                with self._lock:
                    if self._items.get(scope) is item:
                        del self._items[scope]

        result = extract()  # Do not hold cache locks across parsing, PDFium or inference.
        if not result["ocr_pages"] or result["partial_pages"]:
            return result
        try:
            if _version(os.stat(path)) != _version(stat):
                return result
        except OSError:
            return result  # Deleted/moved while the snapshot was being processed.
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError:
            return result  # Never fall back to caching confidential plaintext.
        payload = bytearray()
        for part in json.JSONEncoder(separators=(",", ":")).iterencode(result):
            if len(payload) + len(part) + 28 > self.max_bytes:
                return result
            payload.extend(part.encode("ascii"))
        nonce = os.urandom(12)
        blob = nonce + AESGCM(content_key()).encrypt(nonce, bytes(payload), scope)
        with self._lock:
            self._prune()
            self._items[scope] = (self.clock() + self.ttl, blob)
            self._items.move_to_end(scope)
            while (len(self._items) > self.entries or
                   sum(len(value[1]) for value in self._items.values()) > self.max_bytes):
                self._items.popitem(last=False)
        return result
