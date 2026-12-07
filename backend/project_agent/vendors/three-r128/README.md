# Three.js r128 (classic)

`three.min.js` and `LICENSE` are unmodified copies of `package/build/three.min.js`
and `package/LICENSE` in the [three@0.128.0 npm tarball](https://registry.npmjs.org/three/-/three-0.128.0.tgz)
([upstream release r128](https://github.com/mrdoob/three.js/releases/tag/r128)).
The tarball was verified against the npm registry integrity value:

    sha512-i0ap/E+OaSfzw7bD1TtYnPo3VEplkl70WX5fZqZnfZsE3k3aSFudqrrC9ldFZfYFkn1zwDmBcdGfiIm/hnbyZA==

| File | SHA-256 |
| --- | --- |
| three.min.js | 9274bbcec8d96168626c732b5d31c775aa8cfb7eaa0599bec0c175908a2c1ce2 |
| LICENSE | 7dddf7c5b8fd10ee654db8857d75d104b5557889aa5a91fc4ca545ea7c07062f |

At vendoring time all three pinned CDN URLs in `../../browser-vendors.mjs`
returned exactly the 603445 bytes in the tarball. The 18 HTML files under
`logs/tomb-replay-dec07` contained 20 external script tags, all for the
cdnjs r128 URL. The separate guest-local `three-r182.min.js` is not an alias.

Deploy this directory alongside the resolver; no download or npm install is
needed to resolve a URL. Pass the original string. A miss is not permission
to fetch from the network.
