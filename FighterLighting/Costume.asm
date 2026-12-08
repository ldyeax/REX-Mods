Global fighter lighting [REX-Mods]
.include Source/CM_Addons/AddonAliases.asm

.macro lightingOptions()
{
    lis r6, RXLIGHT_SHADOWS_LOC_HI
    ori r6, r6, RXLIGHT_SHADOWS_LOC_LO
    lis r7, RXLIGHT_NORMALS_LOC_HI
    ori r7, r7, RXLIGHT_NORMALS_LOC_LO
    lis r8, RXLIGHT_TAIL_LOC_HI
    ori r8, r8, RXLIGHT_TAIL_LOC_LO
    lis r12, 0x8054
    lwz r12, -0x111C(r12)       # Callback installed by FighterLighting.rel
    cmpwi r12, 0
    beq- 0x10
    mtctr r12
    bctrl
    b 0x8
    li r3, 0
}

# ftDataTaskResource::init copies the selected path during this call.
HOOK @ $8084D0D8
{
    stwu r1, -0x90(r1)
    stmw r3, 0x0C(r1)
    mr r3, r4
    mr r4, r8
    li r5, 2
    %lightingOptions()
    cmpwi r3, 0
    beq- keepPath
    stw r3, 0x10(r1)
keepPath:
    lmw r3, 0x0C(r1)
    addi r1, r1, 0x90
    lis r12, 0x8085
    subi r12, r12, 0x2B4
    mtctr r12
    bctrl
}

# Recheck a preloaded costume when the global choice of body archive changes.
HOOK @ $80946420
{
    stwu r1, -0x90(r1)
    mflr r0
    stw r0, 8(r1)
    stmw r3, 0x0C(r1)
    lwz r4, 0x48(r30)
    li r5, 3
    %lightingOptions()
    cmpwi r3, 0
    lmw r3, 0x0C(r1)
    beq- keepCostume
    li r3, 0x100
keepCostume:
    lwz r0, 8(r1)
    mtlr r0
    addi r1, r1, 0x90
    rlwinm r0, r5, 0, 24, 31
}
