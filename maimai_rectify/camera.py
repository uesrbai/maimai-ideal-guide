"""Camera model helpers: focal length from plane homographies, pose from a
homography, projection of the two cabinet layers.

Canonical cabinet frame: screen plane z = 0, ring radius = 1, x right, y down.
G = plane->image homography of the screen (inverse of a canonical pose Hcan).
"""
import cv2
import numpy as np


def K_of(f, cx, cy):
    return np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])


def focal_from_homographies(Gs, cx, cy):
    """Least-squares focal length (square pixels, principal point at the image
    centre) from plane->image homographies, using r1.r2 = 0 and |r1| = |r2|.
    Returns f and the per-frame estimates (nan where the frame is uninformative)."""
    T = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1.0]])
    rows_a, rows_b, per = [], [], []
    for G in Gs:
        g = T @ G
        g1, g2 = g[:, 0], g[:, 1]
        # (g1x g2x + g1y g2y) u + g1z g2z = 0 ; (|g1xy|^2 - |g2xy|^2) u + g1z^2 - g2z^2 = 0
        a = np.array([g1[0] * g2[0] + g1[1] * g2[1], g1[0] ** 2 + g1[1] ** 2 - g2[0] ** 2 - g2[1] ** 2])
        b = np.array([g1[2] * g2[2], g1[2] ** 2 - g2[2] ** 2])
        s = np.linalg.norm(a)
        if s == 0:
            per.append(np.nan); continue
        a, b = a / s, b / s
        u = -(a @ b) / (a @ a)
        per.append(1 / np.sqrt(u) if u > 0 else np.nan)
        rows_a.append(a); rows_b.append(b)
    A, B = np.concatenate(rows_a), np.concatenate(rows_b)
    u = -(A @ B) / (A @ A)
    return (1 / np.sqrt(u) if u > 0 else np.nan), np.array(per)


def pose_from_homography(G, K):
    """R (3x3), t (3,) with G ~ K [r1 r2 t]; camera in front of the plane."""
    M = np.linalg.inv(K) @ G
    lam = 2.0 / (np.linalg.norm(M[:, 0]) + np.linalg.norm(M[:, 1]))
    M = M * lam
    if M[2, 2] < 0:                      # plane must be in front of the camera
        M = -M
    r1, r2, t = M[:, 0], M[:, 1], M[:, 2]
    R = np.stack([r1, r2, np.cross(r1, r2)], 1)
    U, _, Vt = np.linalg.svd(R)
    R = U @ Vt
    if np.linalg.det(R) < 0:
        R[:, 2] *= -1
    return R, t


def plane_homography(K, R, t, z):
    """Homography from canonical (x, y) on the plane at height z to image px."""
    return K @ np.stack([R[:, 0], R[:, 1], t + z * R[:, 2]], 1)


def toward_camera(R, t):
    """+1 or -1: the sign of z on the camera's side of the screen plane."""
    C = -R.T @ t
    return 1.0 if C[2] > 0 else -1.0


def project(K, R, t, P):
    p = (K @ (R @ P.T + t[:, None])).T
    return p[:, :2] / p[:, 2:3]


def button_layer_from_screen(G_s, K, h, side):
    """Button-plane homography derived from a (possibly non-physical) screen
    homography: keep the screen layer exactly, add the out-of-plane offset
    along the plane normal implied by it. Returns the plane->image homography
    for the plane z = side*h."""
    M = np.linalg.inv(K) @ G_s
    lam = 2.0 / (np.linalg.norm(M[:, 0]) + np.linalg.norm(M[:, 1]))
    M = M * lam
    if M[2, 2] < 0:
        M = -M
    r3 = np.cross(M[:, 0], M[:, 1])
    r3 /= np.linalg.norm(r3)
    Mb = M.copy()
    Mb[:, 2] = M[:, 2] + side * h * r3
    return K @ Mb
