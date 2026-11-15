 “not allowed” rules :

- Classes and do while: the lexer flags class and do as unsupported and the compiler stops with a clear message.
- Braces everywhere: agar, warna and jabtak only accept a Block in the grammar, so a brace-less body is a syntax error by construction. Mandatory braces also remove the dangling-else ambiguity (Dragon 4.3).
- Declarations on top: a Block is declarations first, then statements, so a declaration after a statement is a syntax error.
- main: it is checked at link time, not compile time, so a file without main can still be compiled separately.

other rules:
- Globals start at zero.
- No initializer in a declaration, as in your original grammar.
- Structs are not passed or returned by value.
- A non-khali function must end with a top-level wapis.
- Conversions between types are decided in semantic analysis.