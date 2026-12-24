"""Generate a standard Windows .res with VERSIONINFO and multi-resolution application icons."""
from struct import pack


def _pad(value):
    return value + bytes(-len(value) % 4)


def _wide(value):
    return (value+"\0").encode("utf-16-le")


def _node(key, value=b"", children=()):
    string = isinstance(value, str)
    count = len(value)+1 if string else len(value)
    data = _wide(value) if string else value
    head = _pad(pack("<HHH", 0, count, int(string or children != ())) + _wide(key))
    result = head + data
    for child in children:
        result = _pad(result) + child
    return pack("<H", len(result)) + result[2:]


def wrap_credit(plain, keys):
    """Authenticated packaging for the visible byline. Never pass user data."""
    import os
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    packed = plain
    if len(keys) != 3 or any(len(k) != 32 for k in keys):
        raise ValueError('Invalid profile key size')
    for i, key in enumerate(keys, 1):
        aad = ('ToneMatch/4.2.2/attribution/' + str(i)).encode('ascii')
        nonce = os.urandom(12)
        cipher = AESGCM(key)
        layer = cipher.encrypt(nonce, packed, aad)
        if cipher.decrypt(nonce, layer, aad) != packed:
            raise ValueError('Attribution encoding failed')
        packed = nonce + layer
    return packed.hex()


def source_record(plain):
    """Return a portable, independently readable development record."""
    import os
    keys = tuple(os.urandom(32) for _ in range(3))
    return dict(sourceSeal=wrap_credit(plain, keys), material=b''.join(keys).hex())


def open_record(record):
    """Open the source profile for inspection. The local material is public."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if set(record) != {'sourceSeal', 'material'}:
        raise ValueError('Use the source distribution, not a Windows build.')
    material = bytes.fromhex(record['material'])
    data = bytes.fromhex(record['sourceSeal'])
    if len(material) != 96 or not 84 < len(data) < 4096:
        raise ValueError('Invalid profile data')
    for i in (3, 2, 1):
        aad = ('ToneMatch/4.2.2/attribution/' + str(i)).encode('ascii')
        key = material[(i-1)*32:i*32]
        data = AESGCM(key).decrypt(data[:12], data[12:], aad)
    return data


def seal_credit(editor):
    """Repack only the public byline with fresh Windows-specific keys."""
    import json
    import re
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    data = editor.read_bytes()
    entries = list(re.finditer(rb'(?m)^const tmCreditPayload = (\{[^\r\n]+\});', data))
    if len(entries) != 1:
        raise ValueError('Expected exactly one attribution record in editor.html')
    match = entries[0]
    plain = open_record(json.loads(match[1]))
    record = json.loads(plain)
    if set(record) != {'github','xhs','url','message'}:
        raise ValueError('Invalid credit profile. Build from a fresh source folder.')
    if not all(type(v) is str and len(v) <= 200 for v in record.values()):
        raise ValueError('Unexpected profile field')
    import hashlib
    import hmac
    # Three independent per-build secrets. The third key is also bound to the
    # exact staged script and license. These are local guards for public text.
    first, second, seed = (AESGCM.generate_key(bit_length=256) for _ in range(3))
    binding = b''.join(hashlib.sha256((editor.parent / f).read_bytes()).digest()
                       for f in ('start.py', 'LICENSE'))
    third = hmac.new(seed, binding, hashlib.sha256).digest()
    packed = wrap_credit(plain, (first, second, third))
    sealed = json.dumps({'sealed': packed}, separators=(',', ':')).encode()
    editor.write_bytes(data[:match.start(1)] + sealed + data[match.end(1):])
    return {'tmhost': first + seed, 'ToneMatch': second}


def version_info(name, credit_key=None):
    fields = {
        "FileDescription": "ToneMatch" if name == "ToneMatch" else "ToneMatch CPython 3.12 host",
        "FileVersion": "4.2.2.0",
        "InternalName": name,
        "OriginalFilename": name + ".exe",
        "ProductName": "ToneMatch",
        "CompanyName": "ToneMatch contributors",
        "LegalCopyright": "Copyright © 2026 ToneMatch contributors",
        "Comments": "Free official edition. No activation or subscription required.",
        "ProductVersion": "4.2.2"
    }
    strings = _node("040904b0", children=[_node(k, v) for k, v in fields.items()])
    translation = _node("Translation", pack("<HH", 0x0409, 1200))
    fixed = pack("<13I", 0xfeef04bd, 0x10000, 0x40002, 0x20000, 0x40002, 0x20000,
                 0x3f, 0, 0x40004, 1, 0, 0, 0)
    version = _node("VS_VERSION_INFO", fixed,
                    [_node("StringFileInfo", children=[strings]),
                     _node("VarFileInfo", children=[translation])])
    prefix = pack("<IIHHHH", 0, 32, 0xffff, 0, 0xffff, 0) + bytes(16)
    header = pack("<IIHHHHIHHII", len(version), 32, 0xffff, 16, 0xffff, 1,
                  0, 0x30, 0x409, 0, 0)
    result = prefix + header + _pad(version)
    if credit_key is not None:
        data = credit_key[name]
        number, length = (422, 64) if name == 'tmhost' else (423, 32)
        if len(data) != length:
            raise ValueError('Unexpected profile resource size')
        result += pack('<IIHHHHIHHII', length, 32, 0xffff, 10, 0xffff, number,
                       0, 0x1030, 0, 0, 0) + data
    return result


def icon_resources(ico):
    # Preserve each PNG from the approved ICO file in its own RT_ICON resource.
    from struct import unpack_from
    reserved, kind, count = unpack_from('<3H', ico)
    if reserved or kind != 1 or count != 17:
        raise ValueError('Expected 17 icon resolutions')
    group, frames = bytearray(ico[:6]), bytearray()
    def res(kind, rid, data):
        return pack('<IIHHHHIHHII',len(data),32,0xffff,kind,0xffff,rid,0,0x1030,0,0,0) + _pad(data)
    for index in range(count):
        at = 6+index*16
        size, pos = unpack_from('<II',ico,at+8)
        frame = ico[pos:pos+size]
        if len(frame) != size or frame[:8] != bytes.fromhex('89504e470d0a1a0a'):
            raise ValueError('Invalid icon frame')
        side = ico[at] or 256
        if unpack_from('>II',frame,16) != (side, side):
            raise ValueError('Mismatched icon dimensions')
        group += ico[at:at+12] + pack('<H', index+1)
        frames += res(3, index+1, frame)
    return frames + res(14, 1, group)
