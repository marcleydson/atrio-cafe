"""Versioned public thumbnails; keep database originals unchanged."""
import base64
import hashlib
from functools import lru_cache
from io import BytesIO
from PIL import Image, ImageOps, UnidentifiedImageError

def version(value):
    # The encoding variant is part of this version; change on new render policy.
    return hashlib.sha256(('webp-v1:'+value).encode()).hexdigest()[:32]

def cover_urls(product):
    value=product.get('image') or ''
    if not value:
        product['image']=''
        return
    path=f"/api/catalog/cover/{product['id']}/{version(value)}"
    product['image']=path+'/thumb'
    product['image_full']=path+'/full'

@lru_cache(maxsize=12)
def webp(value, size):
    if size not in ('thumb','full'):
        raise ValueError('Tamanho inválido')
    try:
        prefix,data=value.split(',',1)
        if prefix not in ('data:image/jpeg;base64','data:image/png;base64','data:image/webp;base64'):
            raise ValueError('Formato inválido')
        raw=base64.b64decode(data,validate=True)
        with Image.open(BytesIO(raw)) as image:
            if image.width*image.height>16_000_000:
                raise ValueError('Imagem grande demais')
            image=ImageOps.exif_transpose(image)
            image.thumbnail((480,480) if size=='thumb' else (1600,1600),Image.Resampling.LANCZOS)
            if image.mode not in ('RGB','RGBA'):
                image=image.convert('RGBA' if 'transparency' in image.info else 'RGB')
            output=BytesIO()
            image.save(output,format='WEBP',quality=82 if size=='thumb' else 88,method=3)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError('Imagem inválida') from exc
