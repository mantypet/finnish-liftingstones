"""Coordinate conversion between ETRS-TM35FIN (EPSG:3067) and WGS84 (JHS 154).

Python standard library only.
"""
from __future__ import annotations

import math


def tm35fin_to_wgs84(easting: float, northing: float) -> tuple[float, float]:
    """ETRS-TM35FIN (UTM zone 35N on GRS80) to latitude, longitude in degrees (JHS 154)."""
    a, f = 6378137.0, 1 / 298.257222101
    k0, lon0, e0 = 0.9996, math.radians(27.0), 500000.0
    n = f / (2 - f)
    a1 = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    e2 = 2 * f - f ** 2
    e = math.sqrt(e2)
    h1 = n / 2 - 2 / 3 * n ** 2 + 37 / 96 * n ** 3 - n ** 4 / 360
    h2 = n ** 2 / 48 + n ** 3 / 15 - 437 / 1440 * n ** 4
    h3 = 17 / 480 * n ** 3 - 37 / 840 * n ** 4
    h4 = 4397 / 161280 * n ** 4
    xi = northing / (a1 * k0)
    eta = (easting - e0) / (a1 * k0)
    xi1 = (xi - h1 * math.sin(2 * xi) * math.cosh(2 * eta) - h2 * math.sin(4 * xi) * math.cosh(4 * eta)
           - h3 * math.sin(6 * xi) * math.cosh(6 * eta) - h4 * math.sin(8 * xi) * math.cosh(8 * eta))
    eta1 = (eta - h1 * math.cos(2 * xi) * math.sinh(2 * eta) - h2 * math.cos(4 * xi) * math.sinh(4 * eta)
            - h3 * math.cos(6 * xi) * math.sinh(6 * eta) - h4 * math.cos(8 * xi) * math.sinh(8 * eta))
    beta = math.asin(math.sin(xi1) / math.cosh(eta1))
    lon = lon0 + math.asin(math.tanh(eta1) / math.cos(beta))
    q = math.asinh(math.tan(beta))
    q1 = q + e * math.atanh(e * math.tanh(q))
    for _ in range(10):
        q1 = q + e * math.atanh(e * math.tanh(q1))
    return round(math.degrees(math.atan(math.sinh(q1))), 6), round(math.degrees(lon), 6)


def wgs84_to_tm35fin(lat: float, lon: float) -> tuple[int, int]:
    """Latitude, longitude in degrees to ETRS-TM35FIN easting, northing in metres (JHS 154)."""
    a, f = 6378137.0, 1 / 298.257222101
    k0, lon0, e0 = 0.9996, math.radians(27.0), 500000.0
    n = f / (2 - f)
    a1 = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    e = math.sqrt(2 * f - f ** 2)
    h = (n / 2 - 2 / 3 * n ** 2 + 5 / 16 * n ** 3 + 41 / 180 * n ** 4,
         13 / 48 * n ** 2 - 3 / 5 * n ** 3 + 557 / 1440 * n ** 4,
         61 / 240 * n ** 3 - 103 / 140 * n ** 4,
         49561 / 161280 * n ** 4)
    phi, lam = math.radians(lat), math.radians(lon)
    q = math.asinh(math.tan(phi)) - e * math.atanh(e * math.sin(phi))
    beta = math.atan(math.sinh(q))
    eta0 = math.atanh(math.cos(beta) * math.sin(lam - lon0))
    xi0 = math.asin(math.sin(beta) * math.cosh(eta0))
    xi = xi0 + sum(hk * math.sin(2 * k * xi0) * math.cosh(2 * k * eta0) for k, hk in enumerate(h, 1))
    eta = eta0 + sum(hk * math.cos(2 * k * xi0) * math.sinh(2 * k * eta0) for k, hk in enumerate(h, 1))
    return round(e0 + a1 * k0 * eta), round(a1 * k0 * xi)
