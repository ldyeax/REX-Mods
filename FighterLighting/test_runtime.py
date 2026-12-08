"""Run the built Wii REL and expansion hooks in a PowerPC CPU emulator."""
import argparse
from itertools import product
import struct
import sys
import unittest
from pathlib import Path

from unicorn import Uc, UC_ARCH_PPC, UC_MODE_BIG_ENDIAN, UC_MODE_PPC32, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.ppc_const import UC_PPC_REG_0, UC_PPC_REG_LR, UC_PPC_REG_PC, UC_PPC_REG_MSR

WORD = struct.Struct(">I")
STOP = 0x817FFFC0
SITES = {0x801A64E8:0x4BFFA79D, 0x801A1FF4:0x4BFFE949, 0x801B1124:0x48053D39,
         0x801AE000:0x48056E5D, 0x801AFE98:0x4BFFAD81, 0x80017904:0x48016E99,
         0x801A1D48:0x4BFFF235, 0x801A1DB0:0x4BFFDF81, 0x801A1DE4:0x4BFFDF4D}


class Lighting(unittest.TestCase):
    def put(self, p, n):
        self.cpu.mem_write(p,WORD.pack(n))

    def word(self, p):
        return WORD.unpack(self.cpu.mem_read(p,4))[0]

    def reg(self, i, n):
        self.cpu.reg_write(UC_PPC_REG_0+i,n)

    def target(self, site):
        delta=self.word(site)&0x03fffffc
        return site+((delta^0x2000000)-0x2000000)

    def return_pointer(self, site, value):
        self.cpu.mem_write(site,struct.pack(">3I",0x3c600000|(value>>16),
                                             0x60630000|(value&65535),0x4e800020))
        self.cpu.ctl_remove_cache(site,site+12)

    def allocate(self, wrapper, block):
        self.return_pointer(0x80204e5c,block)
        self.reg(29,wrapper)
        self.assertEqual(self.call(self.target(0x801b1124),0x81100000,512),block)

    def draw(self, wrapper, pose, actor):
        self.reg(27,wrapper);self.reg(28,pose);self.reg(30,actor+0x144)
        self.call(self.target(0x801a64e8),pose,0,0)

    def stub(self, address, result=None):
        code=(WORD.pack(0x38600000 | result) if result is not None else b"")+bytes.fromhex("4e800020")
        self.cpu.mem_write(address,code)
        self.cpu.ctl_remove_cache(address,address+len(code))

    def call(self, pc, *args, stop=STOP):
        self.reg(1,0x817FE000)
        self.cpu.reg_write(UC_PPC_REG_LR,STOP)
        for i,n in enumerate(args,3): self.reg(i,n)
        self.cpu.emu_start(pc,stop,count=30000)
        self.assertEqual(self.cpu.reg_read(UC_PPC_REG_PC),stop)
        return self.cpu.reg_read(UC_PPC_REG_0+3)

    def setUp(self):
        c=self.cpu=Uc(UC_ARCH_PPC,UC_MODE_PPC32|UC_MODE_BIG_ENDIAN)
        c.mem_map(0x80000000,0x01800000)
        c.mem_map(0x90000000,0x00400000)
        c.reg_write(UC_PPC_REG_MSR,0x2000)
        data=(RELEASE/"pf/plugins/FighterLighting.rel").read_bytes()
        read=lambda off: WORD.unpack_from(data,off)[0]
        base=0x81000000; sections=[0]
        for i in range(1,read(12)):
            off,size=struct.unpack_from(">II",data,read(16)+i*8)
            sections.append(base)
            if off: c.mem_write(base,data[off&~1:(off&~1)+size])
            base+=(size+31)&~31
        pos=read(36)
        while True:
            delta,kind,section,offset=struct.unpack_from(">HBBI",data,pos);pos+=8
            if kind==203:break
            if kind==202: dest=sections[section];continue
            dest+=delta
            if kind==201:continue
            target=sections[section]+offset
            if kind==1:self.put(dest,target)
            elif kind in (4,5,6):
                immediate=target if kind==4 else (target+(0x8000 if kind==6 else 0))>>16
                c.mem_write(dest,struct.pack(">H",immediate&0xffff))
            elif kind==10:self.put(dest,(self.word(dest)&0xfc000003)|((target-dest)&0x03fffffc))
            else:self.fail(f"Unexpected REL relocation {kind}")
        for site,original in SITES.items(): self.put(site,original)
        for addr in (0x801D76E8,0x801D77CC,0x806A83F4,0x803EBE8C,0x8002E79C,0x801A0C84,
                     0x801D7774,0x801F0248,0x801D7AE4,0x801AAC18,0x801A093C,0x801F0208): self.stub(addr)
        self.stub(0x80004338)
        def copy(cpu,*unused):
            dst,src,n=(cpu.reg_read(UC_PPC_REG_0+i) for i in (3,4,5))
            cpu.mem_write(dst,bytes(cpu.mem_read(src,n)))
        c.hook_add(UC_HOOK_CODE,copy,begin=0x80004338,end=0x80004338)
        self.call(sections[data[48]]+read(52))
        self.event=self.word(0x8053eee4)
        self.assertTrue(self.event)
        for site,word in SITES.items():
            self.assertEqual(self.word(site)==word,site not in (0x801B1124,0x801AE000,0x80017904))

    def test_tail_light_on_ordinary_models(self):
        # Load the actual options for each codeset. The tail option must work
        # on an ordinary costume and must leave alpha and specular alone.
        model,actor,world,camera,bone=0x81200000,0x90300000,0x90200000,0x81208000,0x81209000
        wrapper,output=0x81100000,0x81100100
        self.reg(25,wrapper+4)
        self.put(wrapper,model); self.put(model+8,9); self.put(model+0x3c,0x100)
        self.cpu.mem_write(model+0x100,b"FitPokeLizardon00\0"); self.put(model+0x5c,2)
        self.put(actor+0xe8,model); self.put(actor+0xec,world); self.put(bone+16,1)
        self.return_pointer(0x8018ed10,bone); self.return_pointer(0x801a1084,camera)
        self.stub(0x801a0f7c); self.stub(0x801f2418); self.stub(0x8019fd30)
        self.cpu.mem_write(0x801f519c,struct.pack(">3I",0x38000000,0x90030000,0x4e800020))
        def matrix(where,x,y,z):
            self.cpu.mem_write(where,struct.pack(">12f",1,0,0,x,0,1,0,y,0,0,1,z))
        matrix(camera,-3,4,-20)
        captured=[]
        def upload(cpu,*unused):
            p=cpu.reg_read(UC_PPC_REG_0+3)
            captured.append((cpu.reg_read(UC_PPC_REG_0+4),self.word(p+12),
                             struct.unpack(">3f",self.cpu.mem_read(p+40,12))))
        self.cpu.hook_add(UC_HOOK_CODE,upload,begin=0x801f2418,end=0x801f2418)
        mat,shader,chan=0x81230000,0x81230700,0x81231000
        self.put(wrapper+4,mat);self.put(wrapper+8,chan)
        self.cpu.mem_write(mat+0x14,bytes((1,1,1,0)));self.put(mat+40,shader-mat)
        self.cpu.mem_write(shader+0x8f,bytes.fromhex("61c008f8af"))
        self.cpu.mem_write(chan,struct.pack(">5I",63,0xabcdefee,0x756423ef,0x701,0x703))
        channels=[]; bp=[]
        def load_channel(cpu,*unused):
            ptr=self.word(cpu.reg_read(UC_PPC_REG_0+3))
            channels.append((self.word(ptr+8),self.word(ptr+12),self.word(ptr+16),cpu.reg_read(UC_PPC_REG_0+4)))
        self.cpu.hook_add(UC_HOOK_CODE,load_channel,begin=0x8019fd30,end=0x8019fd30)
        self.cpu.mem_map(0xcc008000,4096)
        self.cpu.hook_add(UC_HOOK_MEM_WRITE,lambda cpu,r,p,n,v,data:bp.append(v),
                          begin=0xcc008000,end=0xcc008003)
        for filename in ("data.cmnu","dnet.cmnu"):
            img=(RELEASE/"pf/menu3"/filename).read_bytes();self.cpu.mem_write(0x804e0000,img)
            row=0x804e0000+img.index(b"Charizard Tail Light:")-28
            slot=0x804e0000+img.index(WORD.pack(row),0x2000)
            self.assertEqual(self.word(row+8),0)
            self.put(row+8,1);self.call(self.event,0,0,2,0,0,slot)
            for x in (9,11):
                matrix(world+48,x,5,6)
                self.call(self.target(0x80017904),0);self.draw(wrapper,world,actor)
                self.cpu.mem_write(output,struct.pack(">4I",1,2,4,8))
                self.call(self.target(0x801a1d48),0,output,output+4,output+8,output+12,output+16)
                self.assertEqual(struct.unpack(">4I",self.cpu.mem_read(output,16)),(129,2,4,8))
                self.assertEqual(captured[-1],(128,0xff803000,(x-3,9.,-14.)))
                self.call(self.target(0x801a1db0),wrapper+8,129,2,4,8,output+16,0)
                self.call(self.target(0x801a1ff4),wrapper,0,0)
                self.assertEqual(channels[-2:],[(0x808080ef,0x603,0x703,128),(0x756423ef,0x701,0x703,129)])
                self.assertEqual(bp[-4:],[0x61,0xc018f8af,0x61,0xc008f8af])
            self.put(output,255);before=len(captured)
            self.call(self.target(0x801a1d48),0,output,output+4,output+8,output+12,output+16)
            self.assertEqual(len(captured),before)
            self.call(self.target(0x80017904),0);self.call(self.target(0x80017904),0)
            self.assertEqual(self.word(0x801a1d48),SITES[0x801a1d48])
            self.put(row+8,0);self.call(self.target(0x80017904),0)
            self.assertEqual(self.word(0x801a1d48),SITES[0x801a1d48])
            self.assertEqual(self.word(0x801a64e8),SITES[0x801a64e8])

    def model_fixture(self):
        # One receiver and no proxy triangles. All uninitialized memory is zero.
        m,wrapper,tex,blocks,pose=0x81200000,0x81208000,0x81210000,0x81300000,0x81220000
        colors=m+0x100;header=colors+0x80
        self.put(m+0x5c,1)
        self.put(wrapper,m);self.put(m+8,9);self.put(m+32,0x100);self.put(colors+4,2)
        # The serialized model has an ordinary Color0 before RXL_0, as in
        # black Melee Marth. The authored rig still refers to index zero.
        ordinary=colors+0x180
        self.put(colors+0x24,0x180);self.put(ordinary+12,0x40);self.put(ordinary+8,0x60)
        self.cpu.mem_write(ordinary+0x40,b"Color0\0")
        self.put(ordinary+0x60,0x12345678)
        self.put(colors+0x34,0x80);self.put(header,0x80);self.put(header+12,0x40);self.put(header+8,0x60)
        self.put(header+24,5);self.cpu.mem_write(header+30,b"\0\1")
        self.cpu.mem_write(header+0x40,b"RXL_0\0");self.put(tex+16,0x40);self.put(tex+4,0x140)
        rig=tex+0x40
        self.cpu.mem_write(rig,struct.pack(">4s4H7I4HI2Hf",b"RXL4",1,1,0,0,76,84,84,84,32,0,0,
                                          0,65535,1,1,60,0,0,1/256))
        self.cpu.mem_write(rig+60,struct.pack(">H3h3bb3bb",0,0,0,0,0,0,127,1,127,0,0,0))
        self.cpu.mem_write(pose,struct.pack(">12f",1,0,0,0,0,1,0,0,0,0,1,0))
        self.return_pointer(0x8018d3f0,tex)
        return m,wrapper,tex,blocks,pose

    def test_posed_shadow_and_normal_response(self):
        m,wrapper,tex,actor,pose=self.model_fixture()
        self.put(m+0x5c,2)
        self.cpu.mem_write(m+0x180+30,b"\0\2")
        rig=tex+0x40
        self.cpu.mem_write(rig,struct.pack(">4s4H7I4HI2Hf",b"RXL4",1,3,1,0,92,116,122,122,32,0,0,
                                           0,65535,2,1,60,0,1,1/256))
        for i,z in enumerate((0,3)):
            self.cpu.mem_write(rig+60+16*i,struct.pack(">H3h3bb3bb",0,0,0,z*256,0,0,127,1,127,0,0,0))
        for i,(x,y) in enumerate(((-2,-2),(2,-2),(0,2))):
            self.cpu.mem_write(rig+92+8*i,struct.pack(">H3h",1,x*256,y*256,2*256))
        self.cpu.mem_write(rig+116,struct.pack(">3H",0,1,2))
        self.cpu.mem_write(pose+48,bytes(self.cpu.mem_read(pose,48)))
        state=0x804a5514
        self.cpu.mem_write(state+0x242c,b"\0"+b"\xff"*7)
        self.put(state+0x2c,4)
        self.cpu.mem_write(state+0x2c+16,b"\xff\xff\xff\xff")
        self.cpu.mem_write(state+0x2c+0x2c,struct.pack(">3f",0,0,64))
        self.allocate(wrapper,actor)
        lit=bytes((136,136,136,182)); shadow=bytes((74,74,74,74))
        image=(RELEASE/"pf/menu3/data.cmnu").read_bytes()
        rows,slots=self.load_menu(image)
        self.call(self.event,0,0,2,*slots)
        neutral=bytes([128]*4)
        for shadows,normals,height,expected in (
            (0,0,0,neutral+neutral), (1,0,0,shadow+neutral),
            (0,1,0,lit+lit), (1,1,0,shadow+lit), (1,1,-4,lit+lit),
        ):
            self.put(rows[0]+8,shadows)
            self.put(rows[1]+8,normals)
            self.cpu.mem_write(pose+48+44,struct.pack(">f",height))
            self.call(self.target(0x80017904),0)
            self.draw(wrapper,pose,actor)
            colors=self.cpu.mem_read(m+0x1e0,8)
            self.assertLessEqual(max(abs(x-y) for x,y in zip(colors,expected)),1)
        self.put(rows[0]+8,0)
        self.cpu.mem_write(state+0x2c+0x2c,struct.pack(">3f",64,0,0))
        self.call(self.target(0x80017904),0)
        self.draw(wrapper,pose,actor)
        colors=self.cpu.mem_read(m+0x1e0,4)
        self.assertGreater(colors[0],colors[1])  # A tangent-space light resolves the red basis.

    def load_menu(self,image):
        base=0x804e0000
        self.cpu.mem_write(base,image)
        rows=[]; slots=[]
        for label in (b"Fighter Self-Shadows:",b"Fighter Normal Maps:",b"Charizard Tail Light:"):
            offset=image.index(label)
            row=next(offset-n for n in (28,36) if image[offset-n+6]==n)
            rows.append(base+row)
            slots.append(base+image.index(WORD.pack(base+row),0x2000))
            self.assertEqual(self.word(base+row+8),0)
        return rows,slots

    def test_assembled_costume_hooks(self):
        buf,loader=0x81100100,0x81101000
        path=b"/fighter/mario/FitMario00.pac\0"
        self.cpu.mem_write(buf,path)
        self.reg(30,loader)
        self.stub(0x8084fd4c)  # Original ftDataTaskResource::init call
        for filename,menu in (("BOOST.GCT","data.cmnu"),("NETBOOST.GCT","dnet.cmnu")):
            code=(RELEASE/filename).read_bytes()
            rows,_=self.load_menu((RELEASE/"pf/menu3"/menu).read_bytes())
            hooks=[]
            for offset,opcode in enumerate((0xc2946420,0xc284d0d8)):
                pc=0x80560000+offset*0x1000
                where=code.index(WORD.pack(opcode))
                length=8*WORD.unpack_from(code,where+4)[0]
                self.cpu.mem_write(pc,code[where+8:where+8+length])
                self.cpu.ctl_remove_cache(pc,pc+length)
                hooks.append((pc,pc+length-4))
            (reload,reload_end),(body,body_end)=hooks
            for port in range(4):
                self.put(loader+0x48,port)
                self.call(body,0,buf,0,0,0,port,stop=body_end)
                previous=False
                for flags in product(range(2),repeat=3):
                    for row,enabled in zip(rows,flags): self.put(row+8,enabled)
                    enhanced=bool(flags[0] or flags[1])
                    result=self.call(reload,47,0,0x12f,stop=reload_end)
                    self.assertEqual(result,0x100 if enhanced!=previous else 47)
                    self.assertEqual(self.cpu.reg_read(UC_PPC_REG_0),47)
                    for present in (0,1):
                        self.stub(0x803ebeb8,present)
                        self.call(body,0,buf,0,0,0,port,stop=body_end)
                        chosen=self.cpu.reg_read(UC_PPC_REG_0+4)
                        expected=path.replace(b"fighter",b"rxlight") if enhanced and present else path
                        self.assertEqual(bytes(self.cpu.mem_read(chosen,len(path))),expected)
                        self.assertEqual(self.cpu.reg_read(UC_PPC_REG_0+8),port)
                    previous=enhanced
                for row in rows: self.put(row+8,0)
            # A missing REL leaves the original body request and comparison intact.
            self.put(0x8053eee4,0)
            self.call(body,0,buf,0,0,0,0,stop=body_end)
            self.assertEqual(self.cpu.reg_read(UC_PPC_REG_0+4),buf)
            self.assertEqual(self.call(reload,47,0,0x12f,stop=reload_end),47)
            self.put(0x8053eee4,self.event)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sd",type=Path,help="built Wii SD tree")
    args=parser.parse_args()
    RELEASE=args.sd.resolve()/"rex_"
    unittest.main(argv=[sys.argv[0]],verbosity=2)
