"""Four-side gap check (criterion of the reference workflow): the gap between
the outer keys and the inner screen should be equal left/right and top/bottom.

Absolute, template-free measurement: build the median of ~120 output frames
(static cabinet), then in polar coordinates around the output centre find, at
every angle, (a) the judgement ring (strongest edge in r 0.92..1.08) and (b)
the outer edge of the key ring (strongest edge in r 1.45..1.80). Fit a circle
to each. If the cabinet is balanced the two circles are concentric:
  L - R = 2 * (cx_out - cx_in),  T - B = 2 * (cy_out - cy_in)
Also reports how round each circle is (shape of the screen) and where the
ring centre sits relative to the frame centre.

usage: python gap_check.py video.mp4 view [debug.jpg]
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
import render3 as r3


def fit_circle(p):
    A = np.column_stack([2 * p[:, 0], 2 * p[:, 1], np.ones(len(p))])
    b = (p ** 2).sum(1)
    for _ in range(3):                                   # robust: drop far points
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
        cx, cy = sol[0], sol[1]
        r = np.sqrt(sol[2] + cx ** 2 + cy ** 2)
        d = np.abs(np.hypot(p[:, 0] - cx, p[:, 1] - cy) - r)
        keep = d < max(2.0, 2.5 * np.median(d))
        A, b, p = A[keep], b[keep], p[keep]
    return cx, cy, r, float(np.median(d))


def ellipse_ratio(p):
    if len(p) < 6:
        return np.nan
    (_, _), (w, h), _ = cv2.fitEllipse(p.astype(np.float32))
    return min(w, h) / max(w, h)


def main():
    path, view = sys.argv[1], sys.argv[2]
    x0, x1, y0, y1 = r3.VIEWS[view]
    if x1 < 1.8:
        print('this view does not show the whole key ring')
        return
    cap = cv2.VideoCapture(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)); W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    R = W / (x1 - x0)
    c0 = np.array([-x0 * R, -y0 * R])                    # where the ring centre should be
    pick = set(range(n // 10, n * 9 // 10, max(1, n // 120)))
    st = []
    for i in range(n):
        ok, f = cap.read()
        if not ok:
            break
        if i in pick:
            st.append(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
    med = np.median(np.array(st), 0).astype(np.float32)
    g = cv2.GaussianBlur(med, (0, 0), 1.5)
    th = np.linspace(0, 2 * np.pi, 360, endpoint=False)

    def edge_points(r_lo, r_hi, sign=0):
        rr = np.arange(r_lo, r_hi, 0.002) * R
        mx = (c0[0] + rr[None, :] * np.sin(th)[:, None]).astype(np.float32)
        my = (c0[1] - rr[None, :] * np.cos(th)[:, None]).astype(np.float32)
        prof = cv2.remap(g, mx, my, cv2.INTER_LINEAR)
        d = np.diff(prof, axis=1)
        d = np.abs(d) if sign == 0 else np.clip(d * sign, 0, None)
        k = np.argmax(d, axis=1)
        strong = d[np.arange(len(th)), k] > np.percentile(d.max(1), 40)
        r = rr[k] + 0.5 * (rr[1] - rr[0])
        p = np.stack([c0[0] + r * np.sin(th), c0[1] - r * np.cos(th)], 1)
        return p[strong]

    # inner: judgement ring; outer: dark bezel -> lighter key bases (brighter outward)
    pin, pout = edge_points(0.92, 1.08), edge_points(1.16, 1.42, sign=+1)
    ci, co = fit_circle(pin), fit_circle(pout)
    lr = 2 * (co[0] - ci[0]); tb = 2 * (co[1] - ci[1])
    print(f'{path} [{view}] ring radius {R:.0f}px')
    print(f'  inner ring  centre offset from frame centre ({ci[0]-c0[0]:+.1f}, {ci[1]-c0[1]:+.1f}) px, '
          f'radius {ci[2]/R:.3f}, roundness {ellipse_ratio(pin):.3f}, fit residual {ci[3]:.1f}px')
    print(f'  key ring    centre offset from frame centre ({co[0]-c0[0]:+.1f}, {co[1]-c0[1]:+.1f}) px, '
          f'radius {co[2]/R:.3f}, roundness {ellipse_ratio(pout):.3f}, fit residual {co[3]:.1f}px')
    print(f'  gap difference  L-R {lr:+.1f} px ({lr/R*100:+.1f}% of ring radius)   '
          f'T-B {tb:+.1f} px ({tb/R*100:+.1f}%)')
    if len(sys.argv) > 3:
        dbg = cv2.cvtColor(med.astype(np.uint8), cv2.COLOR_GRAY2BGR)
        for p in pin: cv2.circle(dbg, tuple(int(v) for v in p), 1, (0, 255, 255), -1)
        for p in pout: cv2.circle(dbg, tuple(int(v) for v in p), 1, (255, 0, 255), -1)
        for c, col in ((ci, (0, 255, 0)), (co, (0, 0, 255))):
            cv2.circle(dbg, (int(c[0]), int(c[1])), int(c[2]), col, 1)
            cv2.drawMarker(dbg, (int(c[0]), int(c[1])), col, cv2.MARKER_CROSS, 14, 2)
        cv2.imwrite(sys.argv[3], dbg)


if __name__ == '__main__':
    main()
