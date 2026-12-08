/* The Code Menu builder provides one pointer slot per global switch. */
static u32 shadowOption, normalOption, tailOption;
static int loadedEnhanced[4];

static int selected(u32 slot) {
    if ((slot >> 16) != 0x804e || (slot & 3)) return 0;
    u32 line = *(volatile u32 *)slot;
    return (line >> 16) == 0x804e && !(line & 3) && *(volatile u32 *)(line + 8) == 1;
}

static const char *costumePath(const char *path, unsigned port, int enhanced) {
    if (port < 4) loadedEnhanced[port] = enhanced;
    if (!enhanced || !path) return path;
    const char *prefix = "/fighter/";
    for (unsigned i = 0; prefix[i]; ++i) if (path[i] != prefix[i]) return path;
    char host[160] = "A:/rex_/pf/rxlight/";
    unsigned i = 0;
    while (path[9+i] && i < sizeof(host)-20) {
        host[19+i] = path[9+i];
        ++i;
    }
    if (path[9+i]) return path;
    host[19+i] = 0;
    void *f = ((void *(*)(const char *,const char *))0x803ebeb8)(host,"r");
    if (!f) return path;
    ((void (*)(void *))0x803ebe8c)(f);
    static char chosen[sizeof(host)];
    for (i = 0; (chosen[i] = host[10+i]); ++i) {}
    return chosen;
}
