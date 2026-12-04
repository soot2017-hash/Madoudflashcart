import struct

def u16(b, o): return struct.unpack_from('<H', b, o)[0]
def u32(b, o): return struct.unpack_from('<I', b, o)[0]

def parse_string_pool(b, off):
    ctype, hsize, size = u16(b, off), u16(b, off+2), u32(b, off+4)
    scount, stylecount, flags, sstart, sstyles = u32(b, off+8), u32(b, off+12), u32(b, off+16), u32(b, off+20), u32(b, off+24)
    utf8 = bool(flags & 0x100)
    offs = [u32(b, off+28+4*i) for i in range(scount)]
    base = off + sstart
    strings = []
    for o in offs:
        p = base + o
        if utf8:
            def declen(p):
                n = b[p]
                if n & 0x80: return ((n & 0x7f) << 8) | b[p+1], p+2
                return n, p+1
            _, p = declen(p)
            blen, p = declen(p)
            strings.append((b[p:p+blen].decode('utf-8'), p, blen))
        else:
            n = u16(b, p)
            if n & 0x8000:
                n = ((n & 0x7fff) << 16) | u16(b, p+2); p += 4
            else:
                p += 2
            strings.append((b[p:p+n*2].decode('utf-16-le'), p, n*2))
    return strings, utf8, off, off + size

def patch_version(manifest, old_code, new_code, old_name, new_name):
    strings = None; utf8flag = None; o = 8
    while o < len(manifest):
        if u16(manifest, o) == 0x0001:
            strings, utf8flag, _, _ = parse_string_pool(manifest, o)
            break
        o += u32(manifest, o+4)
    name_idx = next(i for i, s in enumerate(strings) if s[0] == 'versionCode')
    vname_idx = next(i for i, s in enumerate(strings) if s[0] == 'versionName')
    manifest_name_idx = next(i for i, s in enumerate(strings) if s[0] == 'manifest')
    buf = bytearray(manifest); patched = 0; o = 8
    while o < len(manifest) - 8:
        t = u16(manifest, o); csize = u32(manifest, o+4)
        if t == 0x0102 and csize >= 36:
            elem_name = u32(manifest, o+20)
            attr_start = u16(manifest, o+24); attr_size = u16(manifest, o+26); attr_count = u16(manifest, o+28)
            if elem_name == manifest_name_idx and attr_count:
                base = o + 16 + attr_start
                for k in range(attr_count):
                    a = base + k*attr_size
                    an = u32(manifest, a+4); raw = u32(manifest, a+8)
                    dt = manifest[a+15]; dd = u32(manifest, a+16)
                    if an == name_idx and dt == 0x10 and dd == old_code:
                        struct.pack_into('<I', buf, a+16, new_code); patched += 1
                    if an == vname_idx and dt == 0x03 and raw < len(strings):
                        s, pos, blen = strings[raw]
                        if s == old_name:
                            assert len(new_name) == len(old_name)
                            if utf8flag:
                                buf[pos:pos+blen] = new_name.encode()
                            else:
                                for j, ch in enumerate(new_name):
                                    buf[pos+j*2] = ord(ch)
                            patched += 1
        o += csize
    assert patched == 2, f'unexpected patch count: {patched}'
    return bytes(buf)
