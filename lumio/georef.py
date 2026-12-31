"""Géoréférencement d'une carte scannée ou photographiée (calcul, sans interface)."""
import math
import os
from pathlib import Path

from osgeo import gdal, osr
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsProject

from . import terrain as T
from .langue import tr, trf, trl

gdal.UseExceptions()


def open_image(path, page=1):
    """Chemin d'une image lisible par GDAL. Une page de PDF est d'abord convertie en image (150 dpi)."""
    path = str(path)
    if path.lower().endswith('.pdf'):
        out = str(Path(path).with_name(f'{Path(path).stem}_page{page}.tif'))
        if not os.path.exists(out):
            gdal.SetConfigOption('GDAL_PDF_DPI', '150')
            src = gdal.Open(f'PDF:{page}:{path}') if page > 1 else gdal.Open(path)
            if src is None:
                raise ValueError(tr('Ce PDF ne peut pas être lu. Exportez la page en image (JPG ou PNG), puis réessayez.'))
            gdal.Translate(out, src, format='GTiff')
        return out
    ds = gdal.Open(path)
    if ds is None:
        raise ValueError(tr('Cette image ne peut pas être lue.'))
    return path


def utm_of(crs, points):
    """UTM de la zone des points (pour mesurer les erreurs en mètres)."""
    geo = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem('EPSG:4326'), QgsProject.instance())
    c = geo.transform(QgsPointXY(sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)))
    zone = int((c.x() + 180) // 6) + 1
    return QgsCoordinateReferenceSystem(f'EPSG:{(32600 if c.y() >= 0 else 32700) + zone}')


def solve_affine(gcps):
    """Moindres carrés : X = a0 + a1·px + a2·py, Y = b0 + b1·px + b2·py. gcps : [(px, py, X, Y)]."""
    n = len(gcps)
    if n < 3:
        raise ValueError(tr('Il faut au moins 3 points pour une transformation affine.'))
    # équations normales 3x3
    def lsq(target):
        A = [[0.0] * 3 for _ in range(3)]
        b = [0.0] * 3
        for px, py, X, Y in gcps:
            row = [1.0, px, py]
            v = X if target == 0 else Y
            for i in range(3):
                b[i] += row[i] * v
                for j in range(3):
                    A[i][j] += row[i] * row[j]
        # élimination de Gauss
        M = [A[i] + [b[i]] for i in range(3)]
        for i in range(3):
            p = max(range(i, 3), key=lambda r: abs(M[r][i]))
            M[i], M[p] = M[p], M[i]
            if abs(M[i][i]) < 1e-12:
                raise ValueError(tr('Les points sont alignés : répartissez-les sur toute la carte.'))
            for r in range(3):
                if r != i:
                    f = M[r][i] / M[i][i]
                    M[r] = [a - f * c for a, c in zip(M[r], M[i])]
        return [M[i][3] / M[i][i] for i in range(3)]
    return lsq(0), lsq(1)


def residuals(gcps, crs):
    """Erreur de chaque point en mètres avec la transformation affine, et erreur moyenne (RMS)."""
    a, b = solve_affine(gcps)
    utm = utm_of(crs, [(g[2], g[3]) for g in gcps])
    xform = QgsCoordinateTransform(crs, utm, QgsProject.instance())
    errs = []
    for px, py, X, Y in gcps:
        x = a[0] + a[1] * px + a[2] * py
        y = b[0] + b[1] * px + b[2] * py
        p1, p2 = xform.transform(QgsPointXY(X, Y)), xform.transform(QgsPointXY(x, y))
        errs.append(math.hypot(p1.x() - p2.x(), p1.y() - p2.y()))
    rms = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else 0.0
    return errs, rms


def warp(image, gcps, crs, out, method='affine'):
    """Écrit le GeoTIFF calé. method : 'affine' (polynôme d'ordre 1) ou 'souple' (thin plate spline)."""
    if method == 'souple' and len(gcps) < 6:
        raise ValueError(tr('La transformation souple demande au moins 6 points.'))
    if len(gcps) < 3:
        raise ValueError(tr('Il faut au moins 3 points.'))
    srs = osr.SpatialReference()
    srs.ImportFromWkt(crs.toWkt())
    vrt = str(Path(out).with_suffix('.gcp.vrt'))
    gdal.Translate(vrt, image, format='VRT', GCPs=[gdal.GCP(X, Y, 0, px, py) for px, py, X, Y in gcps],
                   outputSRS=srs.ExportToWkt())
    opts = dict(format='GTiff', dstSRS=srs.ExportToWkt(), dstAlpha=True, resampleAlg='bilinear',
                creationOptions=['COMPRESS=DEFLATE', 'TILED=YES'])
    if method == 'souple':
        opts['tps'] = True
    else:
        opts['polynomialOrder'] = 1
    gdal.Warp(out, vrt, **opts)
    try:
        os.remove(vrt)
    except OSError:
        pass
    return out


def write_points(path, gcps, crs):
    """Fichier .points lisible par le Géoréférenceur de QGIS (pour reprendre le calage à la main)."""
    errs = residuals(gcps, crs)[0] if len(gcps) >= 3 else [0.0] * len(gcps)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(f'#CRS: {crs.toWkt()}\n')
        f.write('mapX,mapY,sourceX,sourceY,enable,dX,dY,residual\n')
        for (px, py, X, Y), e in zip(gcps, errs):
            f.write(f'{X},{Y},{px},{-py},1,0,0,{e}\n')
    return path


def reference_points(layer, name_fields=('localite', 'nom', 'name', 'nom_es', 'nomes', 'formation', 'nom_fosa'),
                     area_fields=('airesante', 'aire', 'as')):
    """Points de référence d'une couche de points : [(libellé, X, Y dans le système de la couche)]."""
    names = layer.fields().names()
    nf = next((n for n in names if T.nkey(n) in name_fields), None)
    af = next((n for n in names if T.nkey(n) in area_fields), None)
    out = []
    for f in layer.getFeatures():
        g = f.geometry()
        if g.isEmpty():
            continue
        p = g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0]
        label = str(f[nf]) if nf and f[nf] not in (None, '') else f'#{f.id()}'
        if af and f[af] not in (None, ''):
            label += f' – {f[af]}'
        out.append((label, p.x(), p.y()))
    return sorted(out, key=lambda t: t[0].lower())
