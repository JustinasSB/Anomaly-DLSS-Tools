#!/usr/bin/env python3
"""Read-only diagnostic for the fail-closed multiplayer signature resolver.

This does not change an executable or inject any code. Python stdlib only.
Usage: python tools/probe_executable.py /path/to/AnomalyDX11AVX.exe
"""
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path

SIGNATURES = {
    "decompress": "40 57 48 83 EC 30 C5 FA 10 05 ?? ?? ?? ?? C5 FA 59 0D",
    "ssfx": "48 89 74 24 10 57 48 83 EC 30 C5 FA 10 ?? ?? ?? ?? ?? C5 E8 57 D2 C5 F8",
    "full_frame": "48 8B C4 55 41 54 48 8D A8 68 FF FF FF 48 81 EC",
    "constructor": "48 89 4C 24 08 55 53 56 57 41 54 41 55 41 56 41 57 48 8D AC 24 ?? ?? ?? ?? B8 ?? ?? ?? 00 E8 ?? ?? ?? ?? 48 2B E0 33 F6 48 8D 99 10 04 00 00",
    "allocator": "48 89 5C 24 08 57 48 83 EC 40 0F B6 84 24 80 00 00 00 48 8B D9 48 8B 0D",
    "renderer": "48 8B C4 55 53 56 57 41 54 41 56 41 57 48 8D 68 A1 48 81 EC ?? ?? 00 00 4C 8B 0D ?? ?? ?? ?? 45 33 FF",
    "renderer_call_context": "48 8B CE E8 ?? ?? ?? ?? 48 8D 4D 80 E8 ?? ?? ?? ?? 44 89 7C 24 40",
}


class PE:
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        d = self.data
        assert d[:2] == b"MZ", "not an MZ executable"
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        assert d[pe:pe+4] == b"PE\x00\x00", "not a PE executable"
        assert struct.unpack_from("<H", d, pe+4)[0] == 0x8664, "not AMD64"
        n = struct.unpack_from("<H", d, pe+6)[0]
        size_opt = struct.unpack_from("<H", d, pe+20)[0]
        start = pe+24+size_opt
        self.sections = []
        for i in range(n):
            o = start + i*40
            name = d[o:o+8].split(b"\0", 1)[0].decode("ascii")
            vsize, rva, rawsize, offset = struct.unpack_from("<IIII", d, o+8)
            flags = struct.unpack_from("<I", d, o+36)[0]
            self.sections.append(dict(name=name, rva=rva, vsize=vsize,
                                      rawsize=rawsize, offset=offset, flags=flags))
        pdata = next(sec for sec in self.sections if sec['name'] == '.pdata')
        block = d[pdata['offset']:pdata['offset']+pdata['rawsize']]
        self.function_starts = {
            struct.unpack_from('<I', block, i)[0]
            for i in range(0, len(block)-11, 12)
            if struct.unpack_from('<I', block, i+4)[0] > struct.unpack_from('<I', block, i)[0]
        }

    def read(self, rva, n):
        for sec in self.sections:
            if sec['rva'] <= rva and rva+n <= sec['rva']+sec['rawsize']:
                start = sec['offset']+rva-sec['rva']
                return self.data[start:start+n]
        raise ValueError(f"RVA 0x{rva:X} is not file-backed")

    def region(self, rva, writable=False, executable=False):
        for sec in self.sections:
            if sec['rva'] <= rva < sec['rva']+sec['vsize']:
                return ((not writable or (sec['flags'] & 0x80000000)) and
                        (not executable or (sec['flags'] & 0x20000000)))
        return False

    def scan(self, pattern):
        parts = pattern.split()
        regex = b''.join(b'.' if part == '??' else re.escape(bytes([int(part,16)]))
                         for part in parts)
        output = []
        for sec in self.sections:
            if not sec['flags'] & 0x20000000:
                continue
            chunk = self.data[sec['offset']:sec['offset']+sec['rawsize']]
            output.extend(sec['rva']+match.start() for match in re.finditer(
                b'(?='+regex+b')', chunk, re.DOTALL))
        return output

    def rip(self, rva, disp_offset, instruction_size):
        return rva+instruction_size+struct.unpack('<i',self.read(rva+disp_offset,4))[0]


def inspect(path):
    exe = PE(path)
    report = dict(file=exe.path.name, size=len(exe.data),
                  sha256=hashlib.sha256(exe.data).hexdigest(),
                  status='unsupported', errors=[], rvas={})
    r = report['rvas']
    for label, signature in SIGNATURES.items():
        matches = exe.scan(signature)
        if len(matches) != 1:
            report['errors'].append(f'{label}: expected 1 signature, found {len(matches)}')
        else:
            r[label] = matches[0]
            if label!='renderer_call_context' and matches[0] not in exe.function_starts:
                report['errors'].append(f'{label}: not a .pdata function entry')
    if report['errors']:
        return report

    def check(condition, reason):
        if not condition:
            report['errors'].append(reason)

    call = r['renderer_call_context']+3
    r['renderer_callsite'] = call
    check(exe.read(call,1)==b'\xe8' and exe.rip(call,1,5)==r['renderer'],
          'renderer callsite did not target discovered renderer')
    ctor_code = exe.read(r['constructor'], 16384)
    count = sum(1 for i in range(len(ctor_code)-4)
                if ctor_code[i] == 0xE8 and
                r['constructor']+i+5+struct.unpack_from('<i',ctor_code,i+1)[0] == r['allocator'])
    check(count>=10, f'constructor has only {count} direct calls to allocator')

    j = r['decompress']; f = r['full_frame']
    # Optional pause-menu DrawIndexed caller. A successful core signature scan
    # does not guarantee that the 2D function immediately preceding FullFrame
    # retains its call layout; absence must not invalidate DLSS compatibility.
    r['pause_composite_caller'] = f-0x20
    report['pause_composite_anchor_valid'] = (
        f>=0x23 and exe.read(f-0x23,3)==b'\xff\x50\x60')
    r['fov'] = exe.rip(j+6,4,8)
    r['aspect'] = exe.rip(j+0x3e,4,8)
    r['width'] = exe.rip(j+0x4f,2,6)
    r['height'] = exe.rip(j+0x5e,2,6)
    r['frame_counter'] = exe.rip(f+0x75,2,6)
    r['shader_table_root'] = exe.rip(j+0x8f,3,7)
    r['active_level'] = exe.rip(f+0x22b,3,7)
    r['hud_renderer'] = exe.rip(f+0x238,3,7)
    r['shader_tables'] = [r['shader_table_root']+d for d in
                          (0x5f0, 0x580, 0x660, 0x6d0, 0x740, 0x7b0)]
    check(r['aspect']==r['fov']+4,'FOV and aspect globals are not adjacent')
    check(r['height']==r['width']+4,'width and height globals are not adjacent')
    check(r['frame_counter']==r['width']+0x20,'frame counter layout changed')
    check(exe.read(j+0xc3,8)==bytes.fromhex('488b8ccef0050000'),
          'shader table stage-0 indexing changed')
    # Check the exact indexed table offsets and the renderer resource slots.
    decompression = exe.read(j,0x350)
    for index, offset in enumerate((0x5f0,0x580,0x660,0x6d0,0x740,0x7b0)):
        expected = bytes((0x48,0x8b,0x8c,0xc6 if index==5 else 0xce)) + struct.pack('<I',offset)
        check(expected in decompression, f'shader stage {index} index layout changed')
    constructor = exe.read(r['constructor'],0x400)
    for name, signature in {'color': '4c8da938040000',
                            'motion': '4989b668060000',
                            'depth': '4989b628070000'}.items():
        check(bytes.fromhex(signature) in constructor,
              f'{name} resource-slot layout changed')
    check(r['active_level']-r['hud_renderer'] == 0xb0,
          'active-level/HUD gap changed')
    check(all(exe.region(v,writable=True) for key,v in r.items()
              if key in ('fov','aspect','width','height','frame_counter',
                         'active_level','hud_renderer','shader_table_root')),
          'one or more globals fall outside writable sections')
    check(all(exe.region(v,writable=True) for v in r['shader_tables']),
          'shader tables fall outside writable sections')
    if not report['errors']:
        report['status']='compatible_by_signature'  # structural only, not runtime validation
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('exe', type=Path, help='path to DX11-AVX executable')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    report = inspect(args.exe)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print('SHA256:',report['sha256'])
        print('Structural status:',report['status'])
        for label, rva in report['rvas'].items():
            if isinstance(rva, list):
                print(label, ', '.join(f'0x{v:X}' for v in rva))
            else:
                print(label, f'0x{rva:X}')
        for issue in report['errors']:
            print('REJECT:',issue)
        print('NOTE: static compatibility cannot prove in-game runtime behavior.')
    return 0 if report['status']=='compatible_by_signature' else 1


if __name__ == '__main__':
    raise SystemExit(main())
