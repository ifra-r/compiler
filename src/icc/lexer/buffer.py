"""Two-buffer input with sentinels (Dragon Book 3.2.1)."""

SENTINEL = "\0"
DEFAULT_BLOCK_SIZE = 4096


class TwoBufferReader:
    """Reads a text stream in fixed-size blocks.

    Layout, with n = block size:
        [ 0 .. n-1 data ][ n sentinel ][ n+1 .. 2n data ][ 2n+1 sentinel ]
    The scanning pointer `forward` only has to test for the sentinel, never for
    bounds. When it lands on one we decide: end of a block (refill the other
    half) or true end of file (the half that was filled by a short read).
    """

    def __init__(self, stream, block_size: int = DEFAULT_BLOCK_SIZE):
        if block_size < 1:
            raise ValueError("block_size must be at least 1")
        self._n = block_size
        self._stream = stream
        self._buf = [SENTINEL] * (2 * (block_size + 1))
        self._eof_at = None          # index of the sentinel that means real EOF
        self._forward = 0
        self._last_was_eof = False
        self.line, self.col = 1, 1
        self._prev = (1, 1)
        self._fill(0)

    def _fill(self, start: int) -> None:
        data = self._stream.read(self._n)
        k = len(data)
        self._buf[start:start + k] = data
        self._buf[start + k] = SENTINEL
        if k < self._n:              # short read: this half holds the true end
            self._eof_at = start + k

    def getc(self) -> str:
        """Consume and return the next character, '' at true EOF."""
        n = self._n
        while True:
            ch = self._buf[self._forward]
            if ch != SENTINEL:
                break
            if self._forward == self._eof_at:
                self._last_was_eof = True
                return ""
            if self._forward == n:                 # end of first half
                self._fill(n + 1)
                self._forward = n + 1
            elif self._forward == 2 * n + 1:       # end of second half
                self._fill(0)
                self._forward = 0
            else:                                  # a genuine NUL in the source
                break
        self._last_was_eof = False
        self._forward += 1
        self._prev = (self.line, self.col)
        if ch == "\n":
            self.line, self.col = self.line + 1, 1
        else:
            self.col += 1
        return ch

    def retract(self) -> None:
        """Push back the last character returned by getc() (one step only)."""
        if self._last_was_eof:
            return
        self._forward -= 1
        self.line, self.col = self._prev