# KeyShot 工程瘦身

Windows x64 本地工具。检查 KeyShot 工程中的重复预览、曲面镶嵌参数及高面数零件，按需生成更小的工程副本，保留原件。

## 下载和使用

1. 从 [GitHub Releases](https://github.com/panghuhuhu123/keyshot-project-slimmer/releases/latest) 下载名称以 `windows-x64.zip` 结尾的文件并解压。
2. 双击 `KeyShot 工程瘦身 1.15.exe`，拖入 BIP、KSP 或工程文件夹。
3. 点击「工程体检」检查整个队列，或选中一个工程点击「模型体检」查看零件排行。

详细步骤和格式限制见[使用说明](使用说明.md)。

## v1.15 功能

- 普通瘦身清理重复工作室预览。深度与极限瘦身均包含普通清理，并尝试筛除冗余镶嵌记录。
- 模型体检可搜索场景路径，按面数和估算体积排序，识别百万面网格、重复几何及共享实例，支持导出 CSV。
- 「选中轻量化」可以为符合条件的 BIP 独立三角网格设置 75%、50% 或 30% 的目标保留比例。仅在主动选择后减面。

主要使用 KeyShot Studio 2025.1 样本验证。**深度、极限及轻量化为实验功能。减面有损，可能影响外观和后续编辑。** 请保留原件，复开副本并对照试渲。

## 从源码运行

在 Windows x64 上使用 Python 3.12 执行以下命令。

```powershell
python -m pip install -r src/requirements.txt
python src/app.py
```

如需构建单文件程序，在仓库根目录运行 `python -m PyInstaller "src/KeyShot 工程瘦身 1.15.spec"`。仓库包含 Windows x64 减面组件，详见[组件构建说明](src/native/README.md)。

## 使用许可

**个人和公司均可免费使用，包括内部工作和收费客户项目。** 欢迎分享官方下载页，也可免费转发完整的官方发布包。转售、收费下载或随付费产品分发须事先取得书面授权，请联系 `2438843039@qq.com`。详见 [软件许可](LICENSE) 和 [第三方许可](THIRD-PARTY-NOTICES.md)。

本项目由第三方独立开发。KeyShot 是其权利人的商标。
