/* Native GX directional normal lighting and per-fighter shadow mapping, RSBE01.
 * Model-space records and draw visibility come from the same MDL0 as the color
 * arrays. The original material still supplies stage color, alpha and effects. */
typedef unsigned char u8;
typedef signed char s8;
typedef unsigned short u16;
typedef short s16;
typedef unsigned int u32;
/* Clang lowers some by-value structure copies to the freestanding C ABI. */
__attribute__((visibility("hidden"))) void *memcpy(void *out, const void *in, u32 n) {
    return ((void *(*)(void*,const void*,u32))0x80004338)(out,in,n);
}
typedef struct { float x, y, z; } Vec;
typedef struct { float r[3][4]; } Matrix;
typedef struct { Vec row[3]; } NormalMatrix;
typedef struct { u16 node; s16 xyz[3]; } Vertex;
typedef struct { Vertex vertex; s8 normal[3], hand, tangent[3], pad; } Sample;
typedef struct { u16 color, vis, count, visible; u32 samples; u16 first, triangles; } Group;
typedef struct {
    u32 magic;
    u16 groups, vertices, triangles, lightSet;
    u32 vertexOffset, triangleOffset, size;
    u32 streamOffset, bankSize, epoch, banksUsed;
    Group group[];
} Rig;
typedef struct { u16 v[3]; } Triangle;
/* RXL3 stores this descriptor immediately after the group table. */
typedef struct { u16 node, reserved; float radius; } FlameSource;
typedef struct { Vec position; float inverseRadiusSq; } Flame;
typedef struct { Vec u, v, light; float lowX, lowY, step, bias; } Projection;
enum { GRID = 48, MAX_PROXY = 1024 };
static float depth[GRID][GRID];
static Vec projected[MAX_PROXY];
/* Each costume owns its color arrays in its fighter resource heap. */
static float positionUnit=1.f/256;
#include "Options.h"

static float dot(Vec a, Vec b) { return a.x*b.x + a.y*b.y + a.z*b.z; }
static Vec minus(Vec a, Vec b) { return (Vec){a.x-b.x,a.y-b.y,a.z-b.z}; }
static Vec scaled(Vec a, float k) { return (Vec){a.x*k,a.y*k,a.z*k}; }
static Vec cross(Vec a, Vec b) {
    return (Vec){a.y*b.z-a.z*b.y, a.z*b.x-a.x*b.z, a.x*b.y-a.y*b.x};
}
static float inverseSqrt(float d) {
    float k;
    __asm__("frsqrte %0,%1" : "=f"(k) : "f"(d));
    return k*(1.5f - .5f*d*k*k);
}
static Vec normalized(Vec a) {
    float d = dot(a,a);
    return d > 1e-12f ? scaled(a,inverseSqrt(d)) : (Vec){0,0,1};
}
static Vec position(const Matrix *matrices, Vertex v) {
    const Matrix *m = matrices + v.node;
    float x = v.xyz[0]*positionUnit, y = v.xyz[1]*positionUnit, z = v.xyz[2]*positionUnit;
    return (Vec){m->r[0][0]*x+m->r[0][1]*y+m->r[0][2]*z+m->r[0][3],
                 m->r[1][0]*x+m->r[1][1]*y+m->r[1][2]*z+m->r[1][3],
                 m->r[2][0]*x+m->r[2][1]*y+m->r[2][2]*z+m->r[2][3]};
}
static Vec project(const Projection *p, Vec v) { return (Vec){dot(p->u,v),dot(p->v,v),dot(p->light,v)}; }
static float min(float a,float b) { return a<b?a:b; }
static float max(float a,float b) { return a>b?a:b; }
static int visible(const Group *g, const u8 *vis) { return vis && g->vis!=65535 ? vis[g->vis] : g->visible; }

static Vec keyLight(int set, const Matrix *model) {
    /* G3DState's current view-space light setting, also used by LoadLightSet.
     * Each set has eight signed light IDs. Specular half-vector lights use a
     * synthetic GX position and are excluded from the diffuse shadow pass. */
    const u8 *state = (const u8*)0x804a5514;
    const s8 *ids = (const s8*)(state + 0x242c + 12*set);
    Vec key = {-.45f,.76f,.48f};
    int best = 0;
    for (int i = 0; i < 8; ++i) {
        if (ids[i] < 0) continue;
        const u8 *obj = state + 0x2c + ids[i]*0x44;
        if ((*(const u32*)obj & 12) != 4) continue;
        int brightness = 3*obj[16] + 6*obj[17] + obj[18];
        if (brightness <= best) continue;
        const float *p = (const float*)(obj+0x2c);
        Vec direction = {p[0]-model->r[0][3], p[1]-model->r[1][3], p[2]-model->r[2][3]};
        if (dot(direction,direction)>1e-8f) { key = direction; best = brightness; }
    }
    return normalized(key);
}
static int pixelEdge(float value) {
    if (!(value>-.5f)) return 0;
    if (value>=GRID-.5f) return GRID;
    return (int)(value+.5f);
}
static void raster(const Vec *a,const Vec *b,const Vec *c) {
    if (a->y>b->y) { const Vec *swap=a; a=b; b=swap; }
    if (b->y>c->y) { const Vec *swap=b; b=c; c=swap; }
    if (a->y>b->y) { const Vec *swap=a; a=b; b=swap; }
    int first=pixelEdge(a->y), middle=pixelEdge(b->y), end=pixelEdge(c->y);
    if (first>=end) return;
    float bx=b->x-a->x, by=b->y-a->y, cx=c->x-a->x, cy=c->y-a->y;
    float det=bx*cy-by*cx;
    if (!(det<-.0001f || det>.0001f)) return;
    float dx=(cy*(b->z-a->z)-by*(c->z-a->z))/det;
    float longSlope=cx/cy, longDepth=(c->z-a->z)/cy;
    float longX=a->x+(first+.5f-a->y)*longSlope;
    float longZ=a->z+(first+.5f-a->y)*longDepth;
    for (int half=0;half<2;half++) {
        const Vec *from=half?b:a, *to=half?c:b;
        int stop=half?end:middle;
        if (first>=stop) continue;
        float slope=(to->x-from->x)/(to->y-from->y);
        float shortX=from->x+(first+.5f-from->y)*slope;
        for (;first<stop;first++,shortX+=slope,longX+=longSlope,longZ+=longDepth) {
            int left=pixelEdge(det>0?longX:shortX), right=pixelEdge(det>0?shortX:longX);
            float z=longZ+(left+.5f-longX)*dx;
            for (int x=left;x<right;x++,z+=dx) depth[first][x]=max(depth[first][x],z);
        }
    }
}
static Projection shadowMap(const Rig *rig, const Matrix *pose, const u8 *vis, int shadows) {
    Projection p = {.step=1};
    p.light = keyLight(rig->lightSet,pose);
    if (!shadows) return p;
    Vec axis = p.light.y > .93f || p.light.y < -.93f ? (Vec){1,0,0} : (Vec){0,1,0};
    p.u=normalized(cross(axis,p.light)); p.v=cross(p.light,p.u);
    p.lowX=p.lowY=1e20f;
    float highX=-1e20f, highY=-1e20f;
    const Vertex *points=(const Vertex*)((const u8*)rig+rig->vertexOffset);
    for (int i=0;i<rig->vertices;i++) {
        Vec v=project(&p,position(pose,points[i])); projected[i]=v;
        p.lowX=min(p.lowX,v.x); p.lowY=min(p.lowY,v.y);
        highX=max(highX,v.x); highY=max(highY,v.y);
    }
    p.step=max(.0001f,max(highX-p.lowX,highY-p.lowY)/(GRID-3));
    p.bias=p.step*1.25f; p.lowX-=p.step; p.lowY-=p.step;
    float inv=1.f/p.step;
    for (int i=0;i<rig->vertices;i++) {
        projected[i].x=(projected[i].x-p.lowX)*inv;
        projected[i].y=(projected[i].y-p.lowY)*inv;
    }
    for(int y=0;y<GRID;y++) for(int x=0;x<GRID;x++) depth[y][x]=-1e20f;
    const Triangle *tri=(const Triangle*)((const u8*)rig+rig->triangleOffset);
    for(int i=0;i<rig->groups;i++) {
        const Group *g=rig->group+i;
        if (!visible(g,vis)) continue;
        for(int j=g->first;j<g->first+g->triangles;j++)
            raster(projected+tri[j].v[0],projected+tri[j].v[1],projected+tri[j].v[2]);
    }
    return p;
}
enum { FULL_LIGHT=108*256 };
static int strengthAt(float s, float t, float z) {
    if (!(s>=0 && s<GRID-1 && t>=0 && t<GRID-1)) return FULL_LIGHT;
    int x=(int)s, y=(int)t;
    const float *upper=depth[y]+x, *lower=depth[y+1]+x;
    int mask=(upper[0]<=z) | ((upper[1]<=z)<<1) | ((lower[0]<=z)<<2) | ((lower[1]<=z)<<3);
    if (mask==15) return FULL_LIGHT;
    if (!mask) return 0;
    float fx=s-x, fy=t-y;
    float top=(mask&1 ? 1-fx : 0)+(mask&2 ? fx : 0);
    float bottom=(mask&4 ? 1-fx : 0)+(mask&8 ? fx : 0);
    return (int)(FULL_LIGHT*((1-fy)*top+fy*bottom));
}
typedef struct { Vec axis; float offset; } Plane;
typedef struct { Plane s,t,z; int light[3], node; unsigned generation; } Receiver;
static Receiver receivers[64];
static unsigned generation;
static Plane plane(const Matrix *m, Vec axis, float scale, float offset) {
    Plane p;
    float k=scale*positionUnit;
    p.axis=(Vec){(m->r[0][0]*axis.x+m->r[1][0]*axis.y+m->r[2][0]*axis.z)*k,
                 (m->r[0][1]*axis.x+m->r[1][1]*axis.y+m->r[2][1]*axis.z)*k,
                 (m->r[0][2]*axis.x+m->r[1][2]*axis.y+m->r[2][2]*axis.z)*k};
    p.offset=(m->r[0][3]*axis.x+m->r[1][3]*axis.y+m->r[2][3]*axis.z)*scale+offset;
    return p;
}
static int component(const s8 *v,const int *l) { return v[0]*l[0]+v[1]*l[1]+v[2]*l[2]; }
/* Signed source normals span -127..127. Express incidence in Q15 so all
 * four GX colors share one float-to-integer conversion for shadow coverage. */
static u8 irradiance(int direct,int strength) {
    if (direct<0) direct=0;
    if (direct>32768) direct=32768;
    return 74+((unsigned)(strength*direct)>>23);
}
static void lightGroup(u8 *rgba, const Sample *s, int count, const Projection *p, const Matrix *pose,
                       int roster, int shadows, int normals) {
    float inv=1.f/p->step;
    for(int i=0;i<count;i++,s++,rgba+=4) {
        int node=s->vertex.node;
        Receiver *r=receivers+(node&63);
        if (r->node!=node || r->generation!=generation) {
            r->s=plane(pose+node,p->u,inv,-p->lowX*inv-.5f);
            r->t=plane(pose+node,p->v,inv,-p->lowY*inv-.5f);
            r->z=plane(pose+node,p->light,1,p->bias);
            Vec l=scaled(normalized(r->z.axis),32768.f/127);
            r->light[0]=(int)(l.x+(l.x<0?-.5f:.5f));
            r->light[1]=(int)(l.y+(l.y<0?-.5f:.5f));
            r->light[2]=(int)(l.z+(l.z<0?-.5f:.5f));
            r->node=node; r->generation=generation;
        }
        Vec pos={s->vertex.xyz[0],s->vertex.xyz[1],s->vertex.xyz[2]};
        int strength=shadows ? strengthAt(dot(r->s.axis,pos)+r->s.offset, dot(r->t.axis,pos)+r->t.offset,
                                          dot(r->z.axis,pos)+r->z.offset) : FULL_LIGHT;
        if (!normals) {
            /* Equal basis weights remove tangent detail. Full visibility is neutral
             * in the material's 2x multiply, including smooth-only materials. */
            u8 value=74+(54*strength)/FULL_LIGHT;
            rgba[0]=rgba[1]=rgba[2]=value;
            rgba[3]=roster ? value : 0;
            continue;
        }
        if (!strength) {
            *(u32*)rgba=roster ? 0x4a4a4a4a : 0x4a4a4aff;
            continue;
        }
        const s8 *n=s->normal,*t=s->tangent;
        const int *l=r->light;
        int x=component(t,l), z=component(n,l);
        int y=((n[1]*t[2]-n[2]*t[1])*l[0]+(n[2]*t[0]-n[0]*t[2])*l[1]+
               (n[0]*t[1]-n[1]*t[0])*l[2])*s->hand/127;
        int center=591*z-418*x, spread=724*y;
        rgba[0]=irradiance((836*x+591*z)>>10,strength);
        rgba[1]=irradiance((center+spread)>>10,strength);
        rgba[2]=irradiance((center-spread)>>10,strength);
        rgba[3]=roster ? irradiance(z,strength) : 255;
    }
}
static Vec linearRow(const Matrix *m, int i) {
    return (Vec){m->r[i][0],m->r[i][1],m->r[i][2]};
}
static Flame locateFlame(const Matrix *pose, const FlameSource *source) {
    const Matrix *bone=pose+source->node;
    float scaleSq=0;
    for (int i=0;i<3;++i) {
        Vec row=linearRow(bone,i);
        scaleSq+=dot(row,row);
    }
    float rangeSq=source->radius*source->radius*(scaleSq/3);
    return (Flame){{bone->r[0][3],bone->r[1][3],bone->r[2][3]},rangeSq>1e-8f ? 1.f/rangeSq : 0};
}
static NormalMatrix normalFallback(const Matrix *m) {
    Vec a=linearRow(m,0), b=linearRow(m,1), c=linearRow(m,2);
    NormalMatrix n={{cross(b,c),cross(c,a),cross(a,b)}};
    /* The inverse transpose is normalized later. Keep the determinant sign. */
    if (dot(a,n.row[0])<0)
        for (int i=0;i<3;++i) n.row[i]=scaled(n.row[i],-1);
    return n;
}
static u8 addIrradiance(u8 base, float direct, float gain) {
    return (u8)min(255,base+gain*max(0,direct));
}
static void addFlame(u8 *rgba, const Sample *s, int count, const Flame *flame,
                     const Matrix *pose, const NormalMatrix *viewNormals, int normals) {
    int last=-1;
    NormalMatrix fallback;
    const NormalMatrix *normal=(void*)0;
    for (int i=0;i<count;i++,s++,rgba+=4) {
        rgba[3]=0;
        Vec ray=minus(flame->position,position(pose,s->vertex));
        float distSq=dot(ray,ray), fraction=distSq*flame->inverseRadiusSq;
        if (!(flame->inverseRadiusSq>0 && fraction<1)) continue;
        int node=s->vertex.node;
        const Matrix *m=pose+node;
        if (node!=last) {
            if (viewNormals) normal=viewNormals+node;
            else { fallback=normalFallback(m); normal=&fallback; }
            last=node;
        }
        Vec localN={s->normal[0],s->normal[1],s->normal[2]};
        Vec n=normalized((Vec){dot(normal->row[0],localN),dot(normal->row[1],localN),dot(normal->row[2],localN)});
        Vec l=scaled(ray,inverseSqrt(max(distSq,1e-8f)));
        float z=dot(n,l);
        float facing=max(0,min(1,.27f+.73f*z));
        if (facing<=0) continue;
        float falloff=(1-fraction)*(1-fraction);
        rgba[3]=(u8)(255.f*falloff*facing+.5f);
        if (!normals) continue;

        /* The pale core also excites the three normal-map directions. Alpha
         * carries the warm diffuse contribution without affecting coverage. */
        Vec localT={s->tangent[0],s->tangent[1],s->tangent[2]};
        Vec t={dot(linearRow(m,0),localT),dot(linearRow(m,1),localT),dot(linearRow(m,2),localT)};
        t=normalized(minus(t,scaled(n,dot(t,n))));
        float x=dot(t,l), y=s->hand*dot(cross(n,t),l), gain=48.f*falloff;
        rgba[0]=addIrradiance(rgba[0],.81649658f*x+.57735027f*z,gain);
        rgba[1]=addIrradiance(rgba[1],-.40824829f*x+.70710678f*y+.57735027f*z,gain);
        rgba[2]=addIrradiance(rgba[2],-.40824829f*x-.70710678f*y+.57735027f*z,gain);
    }
}
static u32 word(const u8 *p,int offset) { return *(const u32*)(p+offset); }
static u8 *entry(u8 *dict,int index) { return dict+word(dict,0x24+index*16); }
static int lightingColors(const u8 *header) {
    const u8 *name=header+word(header,12);
    return name[0]=='R' && name[1]=='X' && name[2]=='L' && name[3]=='_';
}
/* The serialized MDL0 can interleave repeated original Color0 entries with
 * each shape's unique Color1. Rig indices can predate that reordering.
 * Resolve the final resource names before writing any vertex colors. */
typedef struct { u8 *data; unsigned color; } ColorBinding;
static int bindColors(const Rig *rig,u8 *colors,ColorBinding *groups) {
    unsigned count=word(colors,4), found=0;
    for (unsigned j=0;j<rig->groups;j++) groups[j].data=0;
    for (unsigned i=0;i<count;i++) {
        u8 *h=entry(colors,i);
        if (!lightingColors(h)) continue;
        const u8 *p=h+word(h,12)+4;
        unsigned j=0;
        if (*p<'0' || *p>'9') continue;
        while (*p>='0' && *p<='9' && j<rig->groups) j=10*j+*p++-'0';
        if (*p || j>=rig->groups) continue;
        const Group *g=rig->group+j;
        unsigned size=word(h,0), start=word(h,8);
        if (groups[j].data || word(h,24)!=5 || *(u16*)(h+30)!=g->count ||
            start<32 || (start&3) || start>size || 4u*g->count>size-start) return 0;
        groups[j]=(ColorBinding){h+start,i};
        ++found;
    }
    return found==rig->groups;
}
enum { ACTORS=32 };
typedef struct {
    void *instance;
    u8 *model, *colors, **banks;
    const Rig *rig;
    ColorBinding *groups;
    u32 seen;
    int neutral, override;
} Actor;
static Actor actors[ACTORS], *binding;
static int slots, shapeUsers;
static u32 frame=1;
static int lastActor=-1, turn=-1, used;
static void switchDrawing(int enabled);
static void switchShape(int enabled);
static void switchTail(int enabled);
#include "StageFlame.h"
static unsigned align32(unsigned n) { return (n+31)&~31u; }
static int fits(unsigned limit,unsigned offset,unsigned size) {
    return !(offset&1) && offset<=limit && size<=limit-offset;
}
static int validGeometry(const Rig *rig,const u8 *model) {
    unsigned end=sizeof(*rig)+rig->groups*sizeof(Group);
    unsigned views=word(model,0x5c), bones=word(model,0x14);
    if (bones) bones=word(model+bones,4);
    if (!rig->groups || !rig->vertices || rig->vertices>MAX_PROXY || rig->lightSet>=128 ||
        end>rig->size || !fits(rig->size,rig->vertexOffset,rig->vertices*sizeof(Vertex)) ||
        !fits(rig->size,rig->triangleOffset,rig->triangles*sizeof(Triangle))) return 0;
    if (rig->magic==0x52584c33) {
        const FlameSource *source=(const FlameSource*)((const u8*)rig+end);
        if (!fits(rig->size,end,sizeof(*source)) || source->node>=views || !(source->radius>0)) return 0;
    }
    if (rig->magic==0x52584c34 && (!fits(rig->size,end,sizeof(float)) ||
        !(*(const float*)((const u8*)rig+end)>0))) return 0;
    const Vertex *points=(const Vertex*)((const u8*)rig+rig->vertexOffset);
    const Triangle *tri=(const Triangle*)((const u8*)rig+rig->triangleOffset);
    for (int i=0;i<rig->vertices;i++) if (points[i].node>=views) return 0;
    for (int i=0;i<rig->triangles;i++)
        if (tri[i].v[0]>=rig->vertices || tri[i].v[1]>=rig->vertices || tri[i].v[2]>=rig->vertices) return 0;
    for (int i=0;i<rig->groups;i++) {
        const Group *g=rig->group+i;
        if ((g->vis!=65535 && g->vis>=bones) || g->first+g->triangles>rig->triangles ||
            !fits(rig->size,g->samples,g->count*sizeof(Sample))) return 0;
        const Sample *s=(const Sample*)((const u8*)rig+g->samples);
        for (int j=0;j<g->count;j++) if (s[j].vertex.node>=views) return 0;
    }
    return 1;
}
static const Rig *findRig(u8 *model, u8 **colors) {
    if (!model || word(model,8)!=9 || !word(model,0x20)) return 0;
    *colors=model+word(model,0x20);
    unsigned count=word(*colors,4);
    if (!count || count>65535 || !lightingColors(entry(*colors,count-1))) return 0;
    void *bres=model+(int)word(model,12);
    const u8 *tex=((const u8*(*)(void**,const char*))0x8018d3f0)(&bres,"RexLightRig");
    if (!tex) return 0;
    unsigned start=word(tex,16), size=word(tex,4);
    if ((start&3) || !fits(size,start,sizeof(Rig))) return 0;
    const Rig *rig=(const Rig*)(tex+start);
    if (rig->magic<0x52584c32 || rig->magic>0x52584c34 ||
        rig->size>size-start || rig->groups>count || !validGeometry(rig,model)) return 0;
    return rig;
}
static void store(const void *p,unsigned size) {
    ((void(*)(const void*,u32))0x801d7774)(p,size);
}
#include "MaterialStages.h"
static void requireShape(Actor *a) {
    if (a->override) return;
    a->override=1;
    if (++shapeUsers==1) switchShape(1);
}
static void forget(void *instance) {
    for (int i=0;i<slots;i++) if (actors[i].instance==instance) {
        Actor *a=actors+i;
        if (binding==a) binding=0;
        if (a->override && !--shapeUsers) switchShape(0);
        a->instance=0;
        if (turn==i) turn=-1;
        while (slots && !actors[slots-1].instance) --slots;
        if (!slots) switchDrawing(0);
        if (lastActor>=slots) lastActor=-1;
        break;
    }
}
static void beginFrame(void *scheduler) {
    /* renderNormal has completed the previous frame's GXDrawDone on both paths.
     * A retrace can happen in the middle of a slow frame; it must not grant
     * a second update or release a buffer still in use by this frame's GX. */
    turn=-1; used=0; binding=0;
    int i=lastActor;
    for (int n=0;n<slots;n++) {
        if (++i>=slots) i=0;
        if (actors[i].instance && actors[i].seen==frame && !actors[i].neutral) { turn=i; break; }
    }
    ++frame;
    switchTail(selected(tailOption));
    if (tailReceivers) expireTails();
    ((void(*)(void*))0x8002e79c)(scheduler);
}
static void destroyModel(void *instance,int deleting) {
    forget(instance);
    ((void(*)(void*,int))0x801aac18)(instance,deleting);
}
/* ScnMdl stores its allocator for destruction. A large mod fighter can use up
 * its primary resource heap before its animated model instance is created. */
__attribute__((used,noinline)) void *allocateModel(void *allocator,u32 size,u8 *const *res,void **owner) {
    void *(*allocate)(void*,u32)=(void*(*)(void*,u32))0x80204e5c;
    void *(*heapAllocator)(int)=(void*(*)(int))0x80024430;
    u32 (*largestBlock)(int)=(u32(*)(int))0x80024a34;
    *owner=allocator;
    u8 *colors=0;
    const Rig *rig=res ? findRig(*res,&colors) : 0;
    if (!rig) {
        void *plain=allocate(allocator,size);
        if (plain && slots) forget(plain);
        return plain;
    }
    prepareMaterials(*res);
    unsigned extra=0, count=word(colors,4), metadata=align32(rig->groups*sizeof(ColorBinding));
    for (int i=0;i<slots;i++) if (actors[i].model==*res && actors[i].instance && !actors[i].banks && !actors[i].neutral) {
        extra=align32(count*sizeof(u8*));
        for (int j=0;j<rig->groups;j++) extra+=align32(4u*rig->group[j].count);
        break;
    }
    unsigned total=align32(size)+metadata+extra;
    void *block=allocate(allocator,total);
    for (int player=0;!block && player<4;player++) {
        if (allocator!=heapAllocator(18+player)) continue;
        /* Both pools belong to fighters and live for the entire match. */
        int pools[2]={22+player,31};
        for (int i=0;i<2;i++) {
            void *other=heapAllocator(pools[i]);
            if (!other || largestBlock(pools[i])<total) continue;
            block=allocate(other,total);
            if (block) { *owner=other; break; }
        }
        break;
    }
    int neutral=0;
    if (!block) { block=allocate(allocator,size); neutral=1; }
    if (!block) return 0;
    forget(block);
    int slot=0;
    while (slot<slots && actors[slot].instance) ++slot;
    if (slot==ACTORS) return block;
    u8 *dst=(u8*)block+align32(size);
    ColorBinding *groups=neutral ? 0 : (ColorBinding*)dst;
    if (groups && !bindColors(rig,colors,groups)) return block;
    Actor *a=actors+slot;
    if (!slots) switchDrawing(1);
    if (slot==slots) ++slots;
    *a=(Actor){.instance=block,.model=*res,.colors=colors,.rig=rig,.neutral=neutral,
               .groups=groups,.seen=frame-1};
    if (neutral || extra) requireShape(a);
    if (neutral) return block;
    dst+=metadata;
    if (extra) {
        a->banks=(u8**)dst;
        for (unsigned j=0;j<count;j++) a->banks[j]=0;
        dst+=align32(count*sizeof(u8*));
    }
    for (int j=0;j<rig->groups;j++) {
        const Group *g=rig->group+j;
        if (extra) { a->banks[groups[j].color]=groups[j].data=dst; dst+=align32(4u*g->count); }
        u32 *values=(u32*)groups[j].data;
        u32 flat=rig->magic==0x52584c33 ? 0x80808000 : 0x80808080;
        for (int k=0;k<g->count;k++) values[k]=flat;
        store(values,4u*g->count);
    }
    __asm__ volatile("sync" ::: "memory");
    return block;
}
extern void modelAllocation(void);
extern void simpleAllocation(void);
__asm__(".text\n.align 2\nmodelAllocation:\n"
        "stwu 1,-32(1)\nmflr 0\nstw 0,36(1)\n"
        "mr 5,29\naddi 6,1,12\nbl allocateModel\nlwz 28,12(1)\n"
        "lwz 0,36(1)\nmtlr 0\naddi 1,1,32\nblr\n");
__asm__(".text\n.align 2\nsimpleAllocation:\n"
        "stwu 1,-32(1)\nmflr 0\nstw 0,36(1)\n"
        "mr 5,26\naddi 6,1,12\nbl allocateModel\nlwz 25,12(1)\n"
        "lwz 0,36(1)\nmtlr 0\naddi 1,1,32\nblr\n");
/* ScnMdl and ScnMdlSimple keep the independent cached colors for a shared
 * costume alive for exactly as long as the model instance. */
__attribute__((used,noinline)) void shade(u8 *model, const Matrix *pose, const void *const *replacement,
                                         const NormalMatrix *viewNormals, void *instance) {
    binding=0;
    if (tailEnabled) { surface.channel=0; surface.operation=0; }
    if (!pose || !instance) return;
    if (tailEnabled) observeTail(instance,model);
    int i=0;
    while (i<slots && actors[i].instance!=instance) ++i;
    if (i==slots || actors[i].model!=model) return;
    Actor *a=actors+i;
    const Rig *rig=a->rig;
    if (!a->override && replacement && !(*(const u32*)replacement&1) && replacement[15]) {
        u8 *const *native=replacement[15];
        for (int j=0;j<rig->groups;j++) {
            unsigned color=a->groups[j].color;
            u8 *h=native[color];
            if (h && h+word(h,8)!=a->groups[j].data) { requireShape(a); break; }
        }
    }
    if (shapeUsers) binding=a;
    a->seen=frame;
    if (a->neutral || used || (turn>=0 && turn!=i)) return;
    turn=lastActor=i; used=1;
    int hasFlame=rig->magic==0x52584c33, roster=rig->magic==0x52584c34;
    int shadows=selected(shadowOption), normals=selected(normalOption);
    ((void(*)(int))0x801d7ae4)(0);  /* Complete any locked-cache matrix transfer. */
    __asm__ volatile("sync" ::: "memory");
    Flame flame;
    positionUnit=roster ? *(const float*)(rig->group+rig->groups) : 1.f/256;
    if (hasFlame && tailEnabled) {
        const FlameSource *source=(const FlameSource*)(rig->group+rig->groups);
        flame=locateFlame(pose,source);
    }
    const u8 *vis=replacement ? replacement[1] : (void*)0;
    Projection p=shadowMap(rig,pose,vis,shadows);
    ++generation;
    for(int j=0;j<rig->groups;j++) {
        const Group *g=rig->group+j;
        if (!visible(g,vis)) continue;
        u8 *dst=a->groups[j].data;
        const Sample *samples=(const Sample*)((const u8*)rig+g->samples);
        lightGroup(dst,samples,g->count,&p,pose,roster,shadows,normals);
        if (hasFlame) {
            if (tailEnabled) addFlame(dst,samples,g->count,&flame,pose,viewNormals,normals);
            else for (unsigned k=0;k<g->count;k++) dst[4*k+3]=0;
        }
        store(dst,4u*g->count);
    }
    __asm__ volatile("sync" ::: "memory");
    ((void(*)(void))0x801f0248)(); /* GXInvalidateVtxCache */
}
/* Replace one call inside DrawResMdlDirectly. Its nonvolatile r27/r28/r30
 * hold the ResMdl wrapper, view-position array and instance replacements. */
extern void drawLighting(void);
__asm__(".text\n.align 2\ndrawLighting:\n"
        "stwu 1,-32(1)\nmflr 0\nstw 0,36(1)\nstw 4,24(1)\n"
        "lis 12,0x801a\nori 12,12,0x0c84\nmtctr 12\nbctrl\n"
        "lwz 3,0(27)\nmr 4,28\nmr 5,30\nlwz 6,24(1)\n"
        "cmpwi 30,0\nbeq 1f\naddi 7,30,-324\nb 2f\n1: lwz 7,100(1)\n2: bl shade\n"
        "lwz 0,36(1)\nmtlr 0\naddi 1,1,32\nblr\n");

/* A shared MDL0's display list always points at its first instance's array.
 * Select the current instance's bank immediately before submitting the shape. */
static const u32 flatColors[2] __attribute__((aligned(32)))={0x80808080,0x80808000};
static void drawShape(u8 *const *shape, const void *pos, const void *nrm) {
    Actor *a=binding;
    if (a && shape && *shape) {
        u8 *shp=*shape;
        int color=*(const s16*)(shp+0x4e);
        if (shp+(int)word(shp,4)==a->model && (unsigned)color<word(a->colors,4)) {
            u8 *header=entry(a->colors,color);
            const void *data=0;
            if (a->banks) data=a->banks[color];
            else if (lightingColors(header))
                data=a->neutral ? (const void*)(flatColors+(a->rig->magic==0x52584c33)) : header+word(header,8);
            if (data) ((void(*)(int,const void*,int))0x801f0208)(12,data,a->neutral ? 0 : 4);
        }
    }
    int prelit=tailEnabled && surface.channel;
    if (prelit) surfaceState(1);
    ((void(*)(u8 *const*,const void*,const void*))0x801a093c)(shape,pos,nrm);
    if (prelit) surfaceState(0);
}

typedef u32 (*Event)(const char*,unsigned,int,u32,u32,u32);
#define LIGHTING_EVENT (*(volatile Event*)0x8053eee4)
static u32 optionEvent(const char *path,unsigned port,int event,u32 shadow,u32 normal,u32 tail) {
    shadowOption=shadow;
    normalOption=normal;
    tailOption=tail;
    switchTail(selected(tail));
    int enhanced=selected(shadow) || selected(normal);
    if (event==2) return (u32)costumePath(path,port,enhanced);
    return event==3 && port<4 && loadedEnhanced[port]!=enhanced;
}
static struct Hook { volatile u32 *site; u32 original; const void *target; u32 branch; } hooks[]={
    {(void*)0x801b1124,0x48053d39,modelAllocation,0},
    {(void*)0x801ae000,0x48056e5d,simpleAllocation,0},
    {(void*)0x801a64e8,0x4bffa79d,drawLighting,0},
    {(void*)0x801a1ff4,0x4bffe949,drawShape,0},
    {(void*)0x801afe98,0x4bffad81,destroyModel,0},
    {(void*)0x80017904,0x48016e99,beginFrame,0},
    {(void*)0x801a1d48,0x4bfff235,materialTailLights,0},
    {(void*)0x801a1db0,0x4bffdf81,surfaceChannels,0},
    {(void*)0x801a1de4,0x4bffdf4d,surfaceChannels,0}
};
static u32 branchTo(const volatile u32 *site, const void *target) {
    int delta=(int)((u32)target-(u32)site);
    return delta>=-0x2000000 && delta<0x2000000 ? 0x48000001|((u32)delta&0x03fffffc) : 0;
}
static void publish(volatile u32 *site,u32 code) {
    *site=code;
    ((void(*)(const volatile void*,u32))0x801d76e8)(site,4);
    ((void(*)(const volatile void*,u32))0x801d77cc)(site,4);
}
static void setHook(struct Hook *h,int enabled) {
    if (*h->site==(enabled?h->original:h->branch)) publish(h->site,enabled?h->branch:h->original);
}
static void switchShape(int enabled) { setHook(hooks+3,enabled || tailReceivers); }
/* Only intercept model and shape drawing when a visible effect needs it. */
static void switchDrawing(int enabled) {
    setHook(hooks+2,enabled || tailEnabled);
    setHook(hooks+4,enabled);
    if (!enabled) { binding=0; turn=lastActor=-1; used=0; }
}
static void switchTailReceivers(int enabled) {
    if (tailReceivers==enabled) return;
    tailReceivers=enabled;
    surface.channel=0; surface.operation=0;
    switchShape(shapeUsers!=0);
    if (!enabled) {
        s8 *owners=(s8*)0x804a5538;
        for (int i=0;i<8;i++) if (owners[i]<=-2 && owners[i]>=-1-MAX_TAILS) owners[i]=-1;
    }
    for (unsigned i=6;i<sizeof(hooks)/sizeof(*hooks);i++) setHook(hooks+i,enabled);
}
static void switchTail(int enabled) {
    if (tailEnabled==enabled) return;
    tailEnabled=enabled;
    tailCount=0;
    if (!enabled) switchTailReceivers(0);
    setHook(hooks+2,enabled || slots);
}
static const struct { char name[20], author[20]; u32 version[3], core[3]; } info=
    {"Fighter Lighting","REX-Mods",{1,0,0},{0,6,0}};
const void *prolog(void) {
    for (unsigned i=0;i<sizeof(hooks)/sizeof(*hooks);i++) {
        struct Hook *h=hooks+i;
        h->branch=branchTo(h->site,h->target);
        if (*h->site!=h->original || !h->branch) return &info;
    }
    for (unsigned i=0;i<2;i++) publish(hooks[i].site,hooks[i].branch);
    setHook(hooks+5,1);  /* Poll the global tail switch even on an ordinary body. */
    LIGHTING_EVENT=optionEvent;
    return &info;
}
void epilog(void) {
    if (LIGHTING_EVENT==optionEvent) LIGHTING_EVENT=0;
    for (unsigned i=0;i<sizeof(hooks)/sizeof(*hooks);i++)
        if (hooks[i].branch && *hooks[i].site==hooks[i].branch) publish(hooks[i].site,hooks[i].original);
}
void unresolved(void) {}
