"""Bake the looping voice orb. Build-time artwork only; no runtime dependencies."""
from pathlib import Path

import numpy as np
from PIL import Image


def bake():
    rng = np.random.default_rng(412)
    texture = rng.random((256, 256), dtype=np.float32)
    axis = np.linspace(-1, 1, 192, dtype=np.float32)
    x, y = np.meshgrid(axis, axis)
    z = np.sqrt(np.maximum(0, 1 - x*x - y*y))

    def noise(u, v):
        i, j = np.floor(u).astype(int), np.floor(v).astype(int)
        a, b = u-i, v-j
        a, b = a*a*(3-2*a), b*b*(3-2*b)
        return ((1-b)*((1-a)*texture[j%256, i%256] + a*texture[j%256, (i+1)%256])
                + b*((1-a)*texture[(j+1)%256, i%256] + a*texture[(j+1)%256, (i+1)%256]))

    frames = []
    for t in np.linspace(0, 2*np.pi, 160, endpoint=False):
        # Different local currents roll the cloud through itself, not around a static disc.
        u = x*1.75 + .48*z + .65*np.sin(t+1.6*y) + .23*np.sin(2*t-2*x)
        v = y*1.75 - .32*z + .72*np.cos(t-1.7*x) + .29*np.sin(2*t+y)
        u, v = (u + 1.75*noise(u+.5*np.sin(t), v+11),
                v + 1.75*noise(u+21, v+.6*np.cos(t)))
        density = 0
        for weight in (.52, .26, .13, .065, .0325):
            density += weight*noise(u, v)
            u, v = 1.7*u-1.1*v+13, 1.1*u+1.7*v-9
        cloud = np.clip((density-.27)*2.55, 0, 1)
        light = .07 + .70*cloud*cloud + .24*(1-z)*np.clip(.5+.5*y+.35*x, 0, 1)
        frames.append(Image.fromarray((255*np.clip(light, 0, 1)).astype('uint8')).convert('RGB'))
    target = Path(__file__).resolve().parents[1] / 'src/lib/assets/voice-fog.webp'
    frames[0].save(target, save_all=True, append_images=frames[1:], duration=50,
                   loop=0, quality=77, method=4)


if __name__ == '__main__':
    bake()
