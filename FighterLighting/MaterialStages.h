/* Brawl enables and disables the final fighter flash/tint stages by changing
 * the active TEV count. It recognizes the last stage by its konst input and
 * selector. Keep that native suffix last, including on existing baked PACs. */
typedef struct { u32 color, alpha, indirect, order, konst; } TevStage;
static u32 bpData(const u8 *cmd) { return ((u32)cmd[2]<<16)|((u32)cmd[3]<<8)|cmd[4]; }
static void bpWrite(u8 *cmd,u32 value) { cmd[2]=value>>16; cmd[3]=value>>8; cmd[4]=value; }
static TevStage stageAt(const u8 *shader,unsigned i) {
    const u8 *p=shader+0x80+0x30*(i/2);
    unsigned odd=i&1, off=5*odd;
    return (TevStage){bpData(p+15+off),bpData(p+25+off),bpData(p+35+off),
                      (bpData(p+10)>>(12*odd))&0xfff,(bpData(p+5)>>(4+10*odd))&0x3ff};
}
static void putStage(u8 *shader,unsigned i,const TevStage *s) {
    u8 *p=shader+0x80+0x30*(i/2);
    unsigned odd=i&1, off=5*odd, ks=4+10*odd, ts=12*odd;
    bpWrite(p+5,(bpData(p+5)&~(0x3ffu<<ks))|(s->konst<<ks));
    bpWrite(p+10,(bpData(p+10)&~(0xfffu<<ts))|(s->order<<ts));
    bpWrite(p+15+off,s->color); bpWrite(p+25+off,s->alpha); bpWrite(p+35+off,s->indirect);
}
static void prepareShader(u8 *shader) {
    unsigned total=shader[12];
    if (total<3 || total>16) return;
    u32 last=stageAt(shader,total-1).color;
    unsigned added=last==0x18f06f ? 4 : last==0x08f6b0 ? 6 : last==0x18f0bf ? 1 : 0;
    if (!added || total<added+2) return;
    unsigned native=total-added;
    TevStage tail=stageAt(shader,native-1);
    if (((tail.color>>4)&15)!=14 || (tail.konst&31)!=12) return;
    if (added>1 && (stageAt(shader,native).color!=0xc8f8af ||
        stageAt(shader,native+1).color!=0xc8f8a6 || stageAt(shader,native+2).color!=0xc8f8a6)) return;
    unsigned first=native>=3 ? native-2 : native-1;
    TevStage stages[16];
    for (unsigned i=first;i<total;i++) stages[i]=stageAt(shader,i);
    /* The original overlay commonly reads TEV color register 2. Accumulate
     * irradiance in a register the trailing stages don't need as an input. */
    TevStage base=stageAt(shader,first-1);
    unsigned baseColor=base.color>>22, baseAlpha=base.alpha>>22;
    unsigned live=1u<<baseColor;
    for (unsigned i=first;i<native;i++) {
        for (unsigned shift=0;shift<16;shift+=4) {
            unsigned arg=(stages[i].color>>shift)&15;
            if (arg==2 || arg==4 || arg==6) live|=1u<<(arg/2);
        }
    }
    unsigned reg=1;
    while (reg<=3 && (live&(1u<<reg))) ++reg;
    for (unsigned i=0;i<added;i++) {
        TevStage s=stages[native+i];
        if (added>1 && reg>3) {
            /* All three color registers carry authored inputs. Preserve them.
             * RXL4's alpha holds scalar irradiance. RXL3 uses it for fire. */
            s.color=i==0 && added==4 ? 0x18f0bf : 0x08fff0;
            if (i==0 && added==4) s.order=(s.order&~0x380u)|0x80;
        } else if (added>1) {
            if ((s.color>>22)==3) s.color=(s.color&0x3fffff)|(reg<<22);
            for (unsigned shift=0;shift<16;shift+=4)
                if (((s.color>>shift)&15)==6) s.color=(s.color&~(15u<<shift))|((reg*2)<<shift);
        }
        /* GX displays the last written register when the game clips this
         * program. Some Ridley materials end the base pass in TEVREG1. */
        if ((s.color>>22)==0 && baseColor) {
            for (unsigned shift=0;shift<16;shift+=4)
                if (!((s.color>>shift)&15)) s.color|=(baseColor*2)<<shift;
            s.color|=baseColor<<22;
        }
        if (baseAlpha) s.alpha=(s.alpha&~0xc00070u)|(baseAlpha<<22)|(baseAlpha<<4);
        putStage(shader,first+i,&s);
    }
    for (unsigned i=first;i<native;i++) putStage(shader,added+i,&stages[i]);
    store(shader+0x80,0x30*((total+1)/2));
}
static void prepareMaterials(u8 *model) {
    unsigned offset=word(model,40), size=word(model,4);
    if (size<44 || !offset || offset>size || size-offset<24) return;
    u8 *mats=model+offset;
    unsigned count=word(mats,4);
    if (count>(size-offset-24)/16) return;
    for (unsigned i=0;i<count;i++) {
        u8 *mat=entry(mats,i);
        if ((u32)(mat-model)>size-44) continue;
        u8 *shader=mat+(int)word(mat,40);
        if ((u32)(shader-model)<=size && size-(u32)(shader-model)>=512 && word(shader,0)==512)
            prepareShader(shader);
    }
}
