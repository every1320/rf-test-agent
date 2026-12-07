"""Shared RF formulas: dB conversion, cascading 2-port S matrices, impedance-reflection coefficient, noise temperature."""
from __future__ import annotations

import numpy as np

Z0 = 50.0
T0 = 290.0
K_B = 1.380649e-23
C0 = 299_792_458.0


def db10(x):
    return 10 * np.log10(np.maximum(np.abs(x), 1e-300))


def db20(x):
    return 20 * np.log10(np.maximum(np.abs(x), 1e-300))


def dbm2w(p):
    return 1e-3 * 10 ** (np.asarray(p) / 10)


def w2dbm(w):
    return 10 * np.log10(np.maximum(w, 1e-300) / 1e-3)


def gamma_from_z(z, z0=Z0):
    return (z - z0) / (z + z0)


def z_from_gamma(g, z0=Z0):
    return z0 * (1 + g) / (1 - g)


def polar(mag, deg):
    return mag * np.exp(1j * np.deg2rad(deg))


def s2t(s):
    """S(N,2,2) → T(N,2,2) (wave cascading matrix)."""
    s11, s12, s21, s22 = s[:, 0, 0], s[:, 0, 1], s[:, 1, 0], s[:, 1, 1]
    t = np.empty_like(s)
    t[:, 0, 0] = -(s11 * s22 - s12 * s21) / s21
    t[:, 0, 1] = s11 / s21
    t[:, 1, 0] = -s22 / s21
    t[:, 1, 1] = 1 / s21
    return t


def t2s(t):
    t11, t12, t21, t22 = t[:, 0, 0], t[:, 0, 1], t[:, 1, 0], t[:, 1, 1]
    s = np.empty_like(t)
    s[:, 0, 0] = t12 / t22
    s[:, 0, 1] = (t11 * t22 - t12 * t21) / t22
    s[:, 1, 0] = 1 / t22
    s[:, 1, 1] = -t21 / t22
    return s


def cascade(*nets):
    """Cascade several 2-port S(N,2,2) in order."""
    t = s2t(nets[0])
    for n in nets[1:]:
        t = t @ s2t(n)
    return t2s(t)


def line(f, loss_db, delay_s, rho=0.0, rho_period_hz=1.3e9):
    """Line/path 2-port S(N,2,2) with loss, delay and a small reflection (rho)."""
    f = np.atleast_1d(f).astype(float)
    a = 10 ** (-np.asarray(loss_db) / 20) * np.exp(-2j * np.pi * f * delay_s)
    s = np.zeros((f.size, 2, 2), complex)
    s[:, 1, 0] = s[:, 0, 1] = a
    r = rho * np.exp(-2j * np.pi * f / rho_period_hz)
    s[:, 0, 0] = r
    s[:, 1, 1] = r
    return s


def abcd2s(a, z0=Z0):
    A, B, C, D = a[:, 0, 0], a[:, 0, 1], a[:, 1, 0], a[:, 1, 1]
    den = A + B / z0 + C * z0 + D
    s = np.empty_like(a)
    s[:, 0, 0] = (A + B / z0 - C * z0 - D) / den
    s[:, 0, 1] = 2 * (A * D - B * C) / den
    s[:, 1, 0] = 2 / den
    s[:, 1, 1] = (-A + B / z0 - C * z0 + D) / den
    return s


def transducer_gain_unilateral(s21, s11, s22, gs, gl):
    """Pozar eq. (12.5): unilateral transducer gain (linear)."""
    return (np.abs(s21) ** 2 * (1 - np.abs(gs) ** 2) / np.abs(1 - s11 * gs) ** 2
            * (1 - np.abs(gl) ** 2) / np.abs(1 - s22 * gl) ** 2)


def nf_from_noise_params(fmin_db, rn, gopt, gs, z0=Z0):
    """Pozar eq. (12.30): NF (dB) at source reflection Γs from the noise parameters."""
    fmin = 10 ** (np.asarray(fmin_db) / 10)
    f = fmin + 4 * rn / z0 * np.abs(gs - gopt) ** 2 / ((1 - np.abs(gs) ** 2) * np.abs(1 + gopt) ** 2)
    return 10 * np.log10(f)


def lossy_noise_temp(t_in, loss_lin_gain, t_phys=T0):
    """Noise temperature after a lossy element (gain g<1): T_out = g·T_in + (1-g)·T_phys."""
    return loss_lin_gain * t_in + (1 - loss_lin_gain) * t_phys
