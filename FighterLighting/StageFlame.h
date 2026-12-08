/* Follow the posed FireN on native and enhanced bodies. Copy its position
 * while the model is alive. Draws never follow a pointer into a fighter heap. */
enum { MAX_TAILS=8 };
typedef struct {
    void *instance;
    u8 *model;
    unsigned node, seen, uploaded;
    Flame flame;
    const Matrix *camera;
    int slot, projection;
} Tail;
static Tail tails[MAX_TAILS];
static int tailCount, tailEnabled, tailReceivers, drawProjection;
static void switchTailReceivers(int enabled);
typedef struct { u32 flags,material,ambient,color,alpha; } Channel;
typedef struct {
    const Channel *channel;
    u32 operation, mask, diffuse, alpha, specColor, specAlpha, ambient;
    int drawFlags;
} StageSurface;
static StageSurface surface;
static void nativeChannels(const Channel *ch,u32 col,u32 alpha,u32 sc,u32 sa,u32 ambient,int flags) {
    ((void(*)(const Channel**,u32,u32,u32,u32,u32*,int))0x8019fd30)(&ch,col,alpha,sc,sa,&ambient,flags);
}
static void surfaceChannels(const Channel **ch,u32 col,u32 alpha,u32 sc,u32 sa,u32 *ambient,int flags) {
    if (surface.operation && *ch && !((*ch)->color&2) && (((*ch)->flags&0x3f)==0x3f)) {
        surface.channel=*ch;
        surface.diffuse=col; surface.alpha=alpha; surface.specColor=sc; surface.specAlpha=sa;
        surface.ambient=*ambient; surface.drawFlags=flags;
    }
    ((void(*)(const Channel**,u32,u32,u32,u32,u32*,int))0x8019fd30)(ch,col,alpha,sc,sa,ambient,flags);
}
static void surfaceState(int lit) {
    const Channel *ch=surface.channel;
    if (lit) {
        /* On single-pass prelit terrain the authored vertex color is already
         * the diffuse result. Half ambient and twice the original TEV scale
         * retain that result and give the point light room to brighten it. */
        Channel local[2]={ch[0],ch[1]};
        local[0].ambient=0x80808000|(ch[0].ambient&255);
        local[0].color=(ch[0].color&1)|0x602; /* no normal required for prelit vertices */
        nativeChannels(local,surface.mask,surface.alpha,surface.specColor,surface.specAlpha,
                       0xffffff00|(surface.ambient&255),surface.drawFlags);
    } else nativeChannels(ch,surface.diffuse,surface.alpha,surface.specColor,surface.specAlpha,
                          surface.ambient,surface.drawFlags);
    /* NW4R programs these registers with display lists, outside GX's own
     * register cache. Set and restore this exact color operation at the FIFO. */
    *(volatile u8*)0xcc008000=0x61;
    *(volatile u32*)0xcc008000=0xc0000000|((lit ? 0x100000 : 0)+surface.operation);
}

static int projectionType(void) {
    float projection[7];
    ((void(*)(float*))0x801f519c)(projection);
    return projection[0]!=0;
}
static void observeTail(u8 *instance,u8 *model) {
    if (tailReceivers) drawProjection=projectionType();
    if (!model || word(model,8)!=9 || !word(model,0x3c)) return;
    const char *name=(const char*)model+word(model,0x3c);
    const char *prefix="FitPokeLizardon";
    while (*prefix) if (*name++!=*prefix++) return;
    if (!((*name>='0' && *name<='9') || *name=='D')) return;
    u32 addr=(u32)instance;
    if ((addr&3) || !((addr>=0x80004000 && addr<0x817fff00) ||
        (addr>=0x90000000 && addr<0x93ffff00)) || *(u8**)(instance+0xe8)!=model) return;
    const Matrix *pose=*(const Matrix**)(instance+0xec);
    if (!pose) return;
    int i=0, available=tailCount;
    for (;i<tailCount;i++) {
        if (tails[i].instance==instance && tails[i].model==model) break;
        if (frame-tails[i].seen>1) available=i;
    }
    if (i==tailCount) {
        if (available==MAX_TAILS) return;
        const u8 *bone=((const u8*(*)(u8**,const char*))0x8018ed10)(&model,"FireN");
        if (!bone || word(bone,16)>=word(model,0x5c)) return;
        i=available;
        if (i==tailCount) ++tailCount;
        tails[i].instance=instance;
        tails[i].model=model;
        tails[i].node=word(bone,16);
        tails[i].seen=frame-1;
    }
    Tail *tail=tails+i;
    if (!tailReceivers) { drawProjection=projectionType(); switchTailReceivers(1); }
    if (tail->seen==frame) return;
    ((void(*)(int))0x801d7ae4)(0);
    FlameSource source={(u16)tail->node,0,34.f};
    tail->flame=locateFlame(pose,&source);
    tail->seen=frame;
    tail->projection=drawProjection;
    tail->slot=-1;
}
static void expireTails(void) {
    for (int i=0;i<tailCount;i++) if (frame-tails[i].seen<=1) return;
    tailCount=0;
    switchTailReceivers(0);
}

/* G3D has already chosen all the GX lights for this material. Borrow only
 * remaining slots and add them to the diffuse RGB mask. Its signed slot
 * tags let the native loader reclaim a borrowed slot on the next material. */
typedef struct { u32 reserved[3],color; float a[3],k[3]; Vec pos,dir; } GXPoint;
__attribute__((used,noinline)) static void loadTailLights(int set,u32 *color,u32 *alpha,u32 *specColor,
                                        u32 *specAlpha,void *ambient,u8 *mat,u8 **swap) {
    ((void(*)(int,u32*,u32*,u32*,u32*,void*))0x801a0f7c)(set,color,alpha,specColor,specAlpha,ambient);
    surface.channel=0; surface.operation=0;
    if (!tailCount || (unsigned)set>=128) return;
    u32 used=*color|*alpha|*specColor|*specAlpha;
    s8 *owners=(s8*)0x804a5538;
    const Matrix *camera=((const Matrix*(*)(void))0x801a1084)();
    int slot=7; u32 tailMask=0;
    for (int i=0;i<tailCount;i++) {
        Tail *tail=tails+i;
        if (frame-tail->seen>1 || tail->projection!=drawProjection || !(tail->flame.inverseRadiusSq>0)) continue;
        while (slot>=0 && (used&(1u<<slot))) --slot;
        if (slot<0) break;
        if (owners[slot]!=-2-i || tail->slot!=slot || tail->uploaded!=frame || tail->camera!=camera) {
            Vec pos=tail->flame.position;
            GXPoint light={.color=0xff803000,.a={1,0,0},.k={1,0,8*tail->flame.inverseRadiusSq},
                .pos={dot(linearRow(camera,0),pos)+camera->r[0][3],
                      dot(linearRow(camera,1),pos)+camera->r[1][3],
                      dot(linearRow(camera,2),pos)+camera->r[2][3]}};
            ((void(*)(const GXPoint*,unsigned))0x801f2418)(&light,1u<<slot);
            owners[slot]=(s8)(-2-i);
            tail->slot=slot; tail->uploaded=frame; tail->camera=camera;
        }
        tailMask|=1u<<slot--;
    }
    *color|=tailMask;
    if (tailMask && mat) {
        const u8 *mode=swap && swap[2] ? swap[2] : mat+0x14;
        if (mode[1]!=1 || mode[2]!=1 || !word(mat,40)) return;
        const u8 *cmd=mat+(int)word(mat,40)+0x8f;
        if (cmd[0]!=0x61 || cmd[1]!=0xc0) return;
        u32 op=((u32)cmd[2]<<16)|((u32)cmd[3]<<8)|cmd[4];
        /* Texture times raster, or a raster-only material. Other shaders
         * can carry emissive or multi-layer effects in this stage. */
        u32 base=op&~0x100000u;
        if (base==0x08f8af || base==0x08afff || base==0x08fffa) {
            surface.operation=op; surface.mask=tailMask;
        }
    }
}
extern void materialTailLights(void);
__asm__(".text\n.align 2\nmaterialTailLights:\n"
        "lwz 9,0(25)\nmr 10,30\nb loadTailLights\n");
