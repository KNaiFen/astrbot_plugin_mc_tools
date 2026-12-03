# 字体资源

`NotoSansCJKsc-Regular.subset.otf` 来自 Noto CJK Sans，源文件固定到：

- 仓库：`notofonts/noto-cjk`
- 提交：`f8d157532fbfaeda587e826d4cd5b21a49186f7c`
- 源文件：`Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf`
- 源 blob：`dc15562470b4f842321894787a0d066879ccff8b`
- 许可证：SIL Open Font License 1.1，见 `NotoSansCJK-LICENSE.txt`

仓库内文件使用 fonttools `pyftsubset` 生成，保留 GB2312 常用简体中文、ASCII、Latin-1、通用标点、箭头、几何符号和全角字符。子集包含约 7,800 个 Unicode 码点，供趋势图在无系统中文字体的环境稳定渲染。

更新字体时必须保留许可证、固定上游提交、重新运行 PNG 渲染测试，并确认插件压缩包仍低于 AstrBot 市场的 16 MB 限制。
