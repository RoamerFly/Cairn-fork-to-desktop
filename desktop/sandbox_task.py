"""Replay using Python with pydantic-monty 1.7.0. The guest receives data, never paths."""
import ast
import io
from pathlib import Path
import sys
import zipfile
import zlib

import pydantic_monty as monty

CAP = 12 * 1024 * 1024


def binary(value):
    if type(value) in (list,tuple) and len(value)<=CAP:
        if not all(type(b) is int and 0<=b<=255 for b in value):
            raise ValueError("expected byte values from 0 to 255")
        value=bytes(value)
    if type(value) is not bytes or len(value) > CAP:
        raise ValueError("expected bytes, at most 12 MiB")
    return value


def raster(blob, mode='RGB', frame=0):
    from PIL import Image
    if mode not in ('RGB','RGBA','L','P') or type(frame) is not int or not 0 <= frame < 100:
        raise ValueError("invalid mode or frame")
    with Image.open(io.BytesIO(binary(blob)), formats=['PNG','JPEG','WEBP','GIF','BMP']) as im:
        if im.width * im.height > 4_000_000:
            raise ValueError('image too large')
        im.seek(frame)
        return im.width, im.height, im.convert(mode).tobytes()


def metadata(blob):
    from PIL import Image, ExifTags
    with Image.open(io.BytesIO(binary(blob)), formats=['PNG','JPEG','WEBP','GIF','BMP']) as im:
        info = {str(k):str(v)[:2000] for k,v in list(im.info.items())[:64] if k not in ('exif','icc_profile')}
        for k,v in list(im.getexif().items())[:128]:
            if k != 34853:
                info[ExifTags.TAGS.get(k,str(k))]=str(v)[:2000]
        return info


def unpack(blob, index=None):
    with zipfile.ZipFile(io.BytesIO(binary(blob))) as z:
        entries=z.infolist()
        if len(entries)>256 or sum(i.file_size for i in entries)>CAP:
            raise ValueError('archive too large')
        if any(i.flag_bits & 1 for i in entries):
            raise ValueError('protected archive not supported')
        if index is None:
            return [i.filename[:256] for i in entries]
        if type(index) is not int or not 0<=index<len(entries):
            raise IndexError('invalid entry')
        entry=entries[index]
        if entry.compress_type not in (0,8):
            raise ValueError('only stored or deflated entries')
        with z.open(entry) as handle:
            return binary(handle.read(CAP+1))


def inflate(blob):
    d=zlib.decompressobj(47)
    output=d.decompress(binary(blob),CAP+1)
    if not d.eof or len(output)>CAP:
        raise ValueError("incomplete or oversized stream")
    return output


def qr(blob):
    import numpy as np
    import zxingcpp
    w,h,raw=raster(blob,'L')
    return [r.text[:4096] for r in zxingcpp.read_barcodes(np.frombuffer(raw,dtype=np.uint8).reshape(h,w))[:64]]



def archive(blob, index=None):
    """Read a regular member in memory. Never extract paths, links or protected data."""
    raw=binary(blob)
    if len(raw)<8 or not raw.startswith(b'Rar!\x1a\x07'):
        return unpack(raw,index)
    if index is not None and (type(index) is not int or not 0<=index<256):
        raise ValueError("invalid member")
    import ctypes, os
    library=Path(os.environ['SYSTEMROOT'])/'System32'/'archiveint.dll'
    if not library.is_file():
        raise ValueError("Windows RAR reader unavailable")
    os.environ['LIBARCHIVE']=str(library)
    import libarchive
    encrypted=libarchive.ffi.libarchive.archive_entry_is_encrypted
    encrypted.argtypes=[ctypes.c_void_p]
    encrypted.restype=ctypes.c_int
    names=[]
    total=0
    output=bytearray()
    with libarchive.memory_reader(raw,format_name='rar5' if raw[6] else 'rar',filter_name='none') as entries:
        for i,entry in enumerate(entries):
            if encrypted(entry._entry_p):
                raise ValueError("protected archive not supported")
            if i>=256 or entry.size is None or entry.size<0 or entry.size>CAP-total:
                raise ValueError("archive exceeds limits")
            total+=entry.size
            names.append(str(entry.pathname)[:512])
            if i==index:
                if not entry.isfile or entry.linkpath:
                    raise ValueError("only regular files")
                for block in entry.get_blocks():
                    if len(block)>entry.size-len(output):
                        raise ValueError("invalid expanded size")
                    output.extend(block)
                if len(output)!=entry.size:
                    raise ValueError("incomplete archive")
    if index is None:
        return names
    if index>=len(names):
        raise IndexError("invalid member")
    return bytes(output)


def survey(blob):
    """Small inventory of media structure, not inferred answers."""
    raw=binary(blob)
    info={'size':len(raw),'start':raw[:20].hex(),'end':raw[-16:].hex()}
    marks={}
    signatures=[('PNG',b'\x89PNG\r\n\x1a\n'),('JPEG',b'\xff\xd8\xff'),
                     ('GIF',b'GIF8'),('ZIP',b'PK\x03\x04'),('RAR',b'Rar!\x1a\x07'),
                     ('RIFF',b'RIFF'),('ID3',b'ID3'),('PDF',b'%PDF-')]
    for name,sig in signatures:
        offsets=[]
        pos=raw.find(sig)
        while pos>=0 and len(offsets)<12:
            offsets.append(pos)
            pos=raw.find(sig,pos+len(sig))
        if offsets:
            marks[name]=offsets
    info['offsets']=marks
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        stop=raw.find(b'IEND\xaeB\x60\x82')
        if stop>=0 and stop+8<len(raw):
            info['trailing_offset']=stop+8
    if zipfile.is_zipfile(io.BytesIO(raw)):
        info['zip_directory']=True
    from PIL import Image
    try:
        with Image.open(io.BytesIO(raw),formats=['PNG','JPEG','WEBP','GIF','BMP']) as im:
            info.update(format=im.format,size_px=im.size,mode=im.mode)
            if im.width*im.height<=4000000:
                sample=im.crop((0,0,min(48,im.width),1))
                planes={'L':sample.convert('L').tobytes(),'RGB':sample.convert('RGB').tobytes()}
                info['first_pixels']=planes['L'][:16].hex()
                for mode,buf in planes.items():
                    for kind,sig in signatures:
                        if buf.startswith(sig):
                            info.setdefault('pixel_headers',{})[mode]=kind
                if im.format=='GIF':
                    for k in range(1,33):
                        try:
                            im.seek(k)
                        except EOFError:
                            info['frames']=k
                            break
    except (ValueError,SyntaxError,OSError,Image.DecompressionBombError):
        pass
    return info


def pack_plane(blob,bit=0,offset=0,order='big'):
    import numpy as np
    if type(bit) is not int or not 0<=bit<=7 or type(offset) is not int or not 0<=offset<=7 or order not in ('big','little'):
        raise ValueError("invalid bit selection")
    data=np.frombuffer(binary(blob),dtype=np.uint8)
    return np.packbits((data[offset:]>>bit)&1,bitorder=order).tobytes()


def picture(w,h,pixels,mode='L'):
    from PIL import Image
    pixels=binary(pixels)
    if type(w) is not int or type(h) is not int or min(w,h)<1 or w*h>4000000 or mode not in ('L','RGB','RGBA'):
        raise ValueError("invalid image dimensions or mode")
    if len(pixels)!=w*h*len(mode):
        raise ValueError("wrong pixel count")
    buf=io.BytesIO()
    Image.frombytes(mode,(w,h),pixels).save(buf,format='PNG',compress_level=1)
    return binary(buf.getvalue())


def framed(blob,frame):
    from PIL import Image, ImageChops, ImageOps
    w,h,raw=raster(blob,'RGBA',frame)
    top=Image.frombytes('RGBA',(w,h),raw)
    img=Image.new('RGB',(w,h),'white')
    img.paste(top,mask=top.getchannel('A'))
    grey=img.convert('L')
    background=grey.getpixel((0,0))
    box=ImageChops.difference(grey,Image.new('L',grey.size,background)).point(
        lambda p: 255 if p>20 else 0).getbbox()
    if box:
        grey=grey.crop(box)
    if background<128:
        grey=ImageOps.invert(grey)
    return ImageOps.autocontrast(grey)


def preview(blob,frame=0,width=96):
    from PIL import Image
    if type(width) is not int or not 8<=width<=180:
        raise ValueError("use 8 to 180 columns")
    im=framed(blob,frame)
    height=max(1,min(72,round(im.height*width/im.width/2)))
    raw=im.resize((width,height),Image.Resampling.BOX).tobytes()
    return '\n'.join(''.join('@%#*+=-:. '[v*10//256] for v in raw[i:i+width]).rstrip()
                     for i in range(0,len(raw),width))


def ocr(blob,frame=0,angle=0):
    import asyncio
    from PIL import Image, ImageOps
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat
    from winrt.windows.storage.streams import DataWriter
    from winrt.windows.globalization import Language
    if type(angle) not in (float,int) or not -360<=angle<=360:
        raise ValueError("invalid angle")
    img=framed(blob,frame)
    if angle:
        img=img.rotate(angle,expand=True,fillcolor=255,resample=Image.Resampling.BILINEAR)
    scale=min(5,1250/max(img.size))
    img=img.resize(tuple(max(1,round(v*scale)) for v in img.size),Image.Resampling.LANCZOS)
    img=ImageOps.expand(img,24,fill=255)
    engine=OcrEngine.try_create_from_language(Language('en-US')) or OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise ValueError("Windows OCR language missing")
    writer=DataWriter()
    writer.write_bytes(img.tobytes())
    bitmap=SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(),BitmapPixelFormat.GRAY8,img.width,img.height)
    async def read():
        return (await engine.recognize_async(bitmap)).text[:4096]
    try:
        return asyncio.run(read())
    finally:
        bitmap.close()
        writer.close()

def read_lines(blob,frame=0):
    """Estimate the baseline of a compact line and compare opposing orientations."""
    import math
    from PIL import Image
    import numpy as np
    img=framed(blob,frame)
    small=img.copy()
    small.thumbnail((600,600),Image.Resampling.BOX)
    y,x=np.nonzero(np.asarray(small)<128)
    angle=0
    if len(x)>3:
        a,b,c=np.cov([x,y]).flat[[0,1,3]]
        angle=round(math.degrees(math.atan2(2*b,a-c))/2,1)
    orientations=list(dict.fromkeys([angle,angle+180,0]))
    results=[]
    for degrees in orientations:
        corrected=img.rotate(degrees,expand=True,fillcolor=255,resample=Image.Resampling.BICUBIC)
        buf=io.BytesIO()
        corrected.save(buf,format='PNG')
        results.append((degrees,ocr(buf.getvalue())[:400]))
    return results


def spans(blob,minimum=6,limit=64):
    import re
    if type(minimum)!=int or type(limit)!=int or not 3<=minimum<=200 or not 1<=limit<=256:
        raise ValueError("minimum 3..200, limit 1..256")
    # Keep offsets and original boundaries. Do not concatenate unrelated strings.
    out=[]
    for m in re.finditer(rb'[ -~]{%d,}' % minimum,binary(blob)):
        out.append((m.start(),m.end(),m[0][:400].decode('ascii')))
        if len(out)==limit:
            break
    return out


def recode(raw,source,target):
    """Convert legacy text with strict codecs. No lossy replacement or file access."""
    import encodings.aliases
    names={'ascii','utf_8','latin_1','iso8859_1','utf_16','utf_16_le','utf_16_be','cp437',
           'cp1250','cp1251','cp1252','mac_roman','gbk','gb18030','big5','shift_jis'}
    def codec(name):
        if type(name)!=str or len(name)>32:
            raise ValueError('expected character set name')
        key=name.lower().replace('-','_')
        key=encodings.aliases.aliases.get(key,key)
        if key not in names:
            raise ValueError('unsupported text encoding')
        return key
    return binary(binary(raw).decode(codec(source)).encode(codec(target)))


def histogram(blob):
    import numpy as np
    return np.bincount(np.frombuffer(binary(blob),dtype=np.uint8),minlength=256).tolist()


def portable_source(script):
    """Translate two unavailable builtins inside the guest, not in the host interpreter."""
    class ByteCalls(ast.NodeTransformer):
        def visit_Call(self, node):
            self.generic_visit(node)
            fn=node.func
            if (isinstance(fn,ast.Attribute) and fn.attr=='decode' and len(node.args)==1
                    and not node.keywords and isinstance(node.args[0],ast.Constant)
                    and str(node.args[0].value).lower() in ('latin1','latin-1','iso-8859-1')):
                return ast.copy_location(ast.Call(func=ast.Name(id='latin',ctx=ast.Load()),
                                                  args=[fn.value],keywords=[]),node)
            if (isinstance(fn,ast.Attribute) and fn.attr=='from_bytes'
                    and isinstance(fn.value,ast.Name) and fn.value.id=='int'):
                node.func=ast.Name(id='cairn_integer',ctx=ast.Load())
            elif isinstance(fn,ast.Name) and fn.id=='bytearray':
                node.func=ast.Name(id='cairn_array',ctx=ast.Load())
            return node
    tree=ast.fix_missing_locations(ByteCalls().visit(ast.parse(script)))
    return """def cairn_integer(data, byteorder='big', *, signed=False):
    if byteorder not in ('big','little'):
        raise ValueError('invalid byteorder')
    seq = data if byteorder=='big' else data[::-1]
    if len(seq)>4096:
        raise ValueError('integer exceeds limit')
    value = 0
    for b in seq:
        value = value*256+b
    if signed and len(seq) and seq[0]>=128:
        value -= 1 << (len(seq)*8)
    return value
def cairn_array(value=b''):
    if isinstance(value,int):
        return [0]*value
    return list(value)
""" + ast.unparse(tree)


def run(script):
    exe=Path(monty.__file__).parent.parent/'bin'/'monty.exe'
    if not exe.exists():
        exe=Path(sys.executable).with_name('monty.exe')
    data = Path(sys.argv[1]).read_bytes() if len(sys.argv)>1 else sys.stdin.buffer.read()
    limits=dict(max_memory=192*1024*1024, max_feed_duration_secs=14, max_turn_duration_secs=12,
                max_suspensions=1000, max_recursion_depth=120, max_total_sleep_secs=0)
    functions={'raster':raster,'metadata':metadata,'unzip':unpack,'archive':archive,'survey':survey,
               'ocr':ocr,'read_lines':read_lines,'histogram':histogram,'recode':recode,'spans':spans,'preview':preview,'pack_plane':pack_plane,'picture':picture,'inflate':inflate,'qr':qr,
               'latin':lambda b:binary(b).decode('latin1')}
    try:
        if len(sys.argv)>1:
            try:
                hints=survey(data)
                if hints.get('pixel_headers'):
                    print("Detected media headers in decoded pixels:",hints['pixel_headers'],flush=True)
            except Exception:
                pass  # Malformed images can still be inspected as bytes.
        with monty.Monty(binary_path=str(exe) if exe.exists() else None,request_timeout=18) as pool:
            with pool.checkout(limits=limits) as vm:
                vm.feed_run(portable_source(script),inputs={'data':binary(data)},external_lookup=functions)
    except Exception as exc:
        print(type(exc).__name__,str(exc)[:1800],file=sys.stderr)
        raise SystemExit(1)


if __name__=='__main__':
    run(GUEST_SOURCE)
