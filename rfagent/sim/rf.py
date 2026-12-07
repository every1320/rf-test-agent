"""RF 공통 수식: dB 변환, 2-포트 S 행렬 연결, 임피던스-반사계수, 잡음 온도."""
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
    """여러 2-포트 S(N,2,2)를 순서대로 연결."""
    t = s2t(nets[0])
    for n in nets[1:]:
        t = t @ s2t(n)
    return t2s(t)


def line(f, loss_db, delay_s, rho=0.0, rho_period_hz=1.3e9):
    """손실·지연·작은 반사(rho)를 가진 선로/경로 2-포트 S(N,2,2)."""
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
    """Pozar 식 (12.5): 단방향 변환 이득 (선형)."""
    return (np.abs(s21) ** 2 * (1 - np.abs(gs) ** 2) / np.abs(1 - s11 * gs) ** 2
            * (1 - np.abs(gl) ** 2) / np.abs(1 - s22 * gl) ** 2)


def nf_from_noise_params(fmin_db, rn, gopt, gs, z0=Z0):
    """Pozar 식 (12.30): 잡음 파라미터로 소스 반사계수 Γs 에서의 NF(dB)."""
    fmin = 10 ** (np.asarray(fmin_db) / 10)
    f = fmin + 4 * rn / z0 * np.abs(gs - gopt) ** 2 / ((1 - np.abs(gs) ** 2) * np.abs(1 + gopt) ** 2)
    return 10 * np.log10(f)


def lossy_noise_temp(t_in, loss_lin_gain, t_phys=T0):
    """손실 소자(이득 g<1) 통과 후 잡음온도: T_out = g·T_in + (1-g)·T_phys."""
    return loss_lin_gain * t_in + (1 - loss_lin_gain) * t_phys
