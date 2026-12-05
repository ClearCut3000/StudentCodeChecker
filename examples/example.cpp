// Четыре замечания при включении всех правил C++.
int calculate(int a, int b, int c, int d, int e) {
    while (a-- > 0);
    try {
        if (b == 0) throw b;
    } catch (...) {
    }
    if (c < 0) goto finish;
    d += c;
finish:
    return d + e;
}
