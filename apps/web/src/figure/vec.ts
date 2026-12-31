/** Points and directions in space, for the 3D figure. */
export type V3 = [number, number, number]
export const add = (a: V3, b: V3, s = 1): V3 => [a[0] + b[0] * s, a[1] + b[1] * s, a[2] + b[2] * s]
export const sub = (a: V3, b: V3): V3 => add(a, b, -1)
export const mul = (a: V3, s: number): V3 => [a[0] * s, a[1] * s, a[2] * s]
export const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
export const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
export const len = (a: V3) => Math.hypot(a[0], a[1], a[2])
export const unit = (a: V3): V3 => mul(a, 1 / (len(a) || 1))
export const mid = (a: V3, b: V3, t = 0.5): V3 => add(mul(a, 1 - t), b, t)
/** What is left of `a` once its part along the unit vector `n` is taken away. */
export const across = (a: V3, n: V3): V3 => add(a, n, -dot(a, n))
/** `v` turned about the unit vector `axis`, to the body's right. */
export const spin = (v: V3, axis: V3, by: number): V3 =>
  by ? add(add(mul(v, Math.cos(by)), cross(v, axis), Math.sin(by)), axis, dot(axis, v) * (1 - Math.cos(by))) : v
