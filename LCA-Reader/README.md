# LCA Reader

这是一个独立的 Windows 命令行程序，读入 LCA Python 版工程，输出含主工作流 JSON 和静态图片的 ZIP 文件。工具只调用工程容器的读取接口，不加载卡片代码、插件和模型。使用时请只转换自己有权使用的工程。

## 来源及许可

- [wuzhijing88/LCA](https://github.com/wuzhijing88/LCA/tree/c40e997601eb564bdacbb7a597e180f0e6b2b9e2/app_core/lca_format)，提交 c40e997601eb564bdacbb7a597e180f0e6b2b9e2。
- app_core/lca_format 下的 constants.py、container.py、crypto.py、keys.py 保留上游原文。两个空的 __init__.py 仅用于标识包，在此独立程序中不加载上游界面或会话。
- 2026-12-16 新增 reader.py 和 build.bat。本目录程序按 GNU Affero General Public License v3 发布，全文见 LICENSE。构建产物所对应的完整程序源码与构建脚本随附。本程序按现状提供，无任何担保。

## 构建与使用

在 Windows x64 Python 3.12 环境中安装 PyInstaller。在本目录执行 build.bat 将生成 dist/LcaReader.exe。也可直接使用 Python 运行 reader.py。输入与输出参数均可使用短横线表示标准流，写入已有文件会被拒绝。

```powershell
.\dist\LcaReader.exe input.lca output.zip
python reader.py input.lca output.zip
```
