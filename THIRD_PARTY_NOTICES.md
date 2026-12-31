# Third-party notices

The [MIT License](LICENSE) covers Agent Survivor's own code and docs. The files below come from other projects and keep their own terms.

## Remotion Agent Skills (not covered by the MIT License)

- Files: `video/.agents/skills/`
- Source: [remotion-dev/skills](https://github.com/remotion-dev/skills), listed in `video/skills-lock.json`
- Terms: the [Remotion License](https://github.com/remotion-dev/skills/blob/main/LICENSE.md), copyright Remotion. It is not an open source license. It limits who may use the files for free and bars relicensing them.

The season clip in `video/` also needs the Remotion packages, which npm installs under the [same Remotion terms](https://www.remotion.dev/docs/license). They are not stored in this repository. A for-profit organization with more than three employees needs a Remotion company license to use them. The game, the site and the season report run without them.

## Lab logos

- Files: `frontend/src/app/lab-logos.tsx`, generated from `@lobehub/icons-static-svg` 1.102.0 (see `frontend/src/app/LOGOS.md`)
- Source: [lobehub/lobe-icons](https://github.com/lobehub/lobe-icons)
- Terms: MIT for the drawings, text below. The logos are trademarks of their owners, and no license here grants a right to use them as trademarks.

```text
MIT License

Copyright (c) 2023 LobeHub

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Site icon

- File: `frontend/src/app/favicon.ico`, the default icon from the Next.js starter template
- Source: [vercel/next.js](https://github.com/vercel/next.js)
- Terms: MIT, text below. The triangle is Vercel's trademark.

```text
The MIT License (MIT)

Copyright (c) 2025 Vercel, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Fonts

- Files: `frontend/public/fonts/source-serif-4-*.woff2` and `frontend/public/fonts/zilla-slab-*.woff2`
- Terms: SIL Open Font License 1.1. The full texts are beside the fonts, in `LICENSE-source-serif-4.txt` and `LICENSE-zilla-slab.txt`.

## Installed packages

Packages listed in `frontend/package.json`, `video/package.json` and `backend/requirements.txt` are downloaded at install time and keep their own licenses.
