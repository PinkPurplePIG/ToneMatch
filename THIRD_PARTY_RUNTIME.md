# ToneMatch 4.2.2 的 Windows 运行环境

普通用户解压 Windows 版后，保留整个目录即可。开发者若要复现运行环境，使用 Windows x64 上的 CPython 3.12 和单独的虚拟环境，执行 `python -m pip install -r requirements-win.txt`。这一步需要访问 PyPI 或可用的本地 wheel 源。锁文件的散列只覆盖这一平台对应的 8 个 wheel。不要在同一个环境再安装其他 ONNX Runtime 变体。

## 桌面窗口

4.2.2 使用系统 [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)，支持回退至浏览器。用户数据目录位于当前用户的 LocalAppData 下的 ToneMatch/WebView2，导出和下载记录由本机管理。系统、浏览器与第三方组件不受 Python 套接字限制，保密工作请使用符合机构要求的离线环境。软件不会在启动时下载运行时或模型。

Windows 版附带 Microsoft.Web.WebView2 1.0.3719.77 的原版 x64 WebView2Loader.dll，存放在 runtime 子目录。见 [发行页](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3719.77)、[许可证](native/webview2/LICENSE.txt) 与 [第三方声明](native/webview2/NOTICE.txt)。

## 系统组件

- **Microsoft Visual C++ v14 x64**。ONNX Runtime 需要 `MSVCP140.dll` 和 `MSVCP140_1.dll` 等系统库。若报缺失 DLL，可从 [微软说明页](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)获取或[直接下载官方 x64 安装包](https://aka.ms/vc14/vc_redist.x64.exe)，安装或修复后重启应用。CPU 模式也会载入 ONNX Runtime。
- **Windows Media Foundation**。OpenCV 依赖 `MFPlat.dll`、`MF.dll` 和 `MFReadWrite.dll`。Windows N 若缺少这些组件，按[微软说明](https://support.microsoft.com/en-us/windows/experience/platform-variants/media-feature-pack-for-windows-10-11-n-february-2023)安装可选功能 Media Feature Pack 并重启系统。
- **GPU 推理**。通过 [DirectML 执行提供程序](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html)使用支持 DirectX 12 的显卡及驱动，无需安装 CUDA 工具包。若显卡初始化或推理失败，可运行 `CPU.cmd`。编辑器预览和导出使用的浏览器图形加速与模型推理分开控制。

## 版本与原始声明

软件本身的开源许可仅覆盖项目拥有权利并明确授权的部分。第三方组件各自遵循其随附条款。下表按 Windows 版实际元数据列出。路径以 `runtime/` 为起点，`site/` 代表 `Lib/site-packages/`。模型许可另见模型说明。

| 组件与上游 | 版本 | 原始许可及声明位置 |
| --- | --- | --- |
| [Python 嵌入版](https://www.python.org/downloads/release/python-31210/) | 3.12.10 x64 | `LICENSE.txt`，含 Python 及附带组件说明 |
| [NumPy](https://pypi.org/project/numpy/2.2.6/) | 2.2.6 | `site/numpy-2.2.6.dist-info/LICENSE.txt`，含 OpenBLAS 等组件声明，另见 NumPy 子目录内许可 |
| [OpenCV Headless](https://pypi.org/project/opencv-python-headless/4.12.0.88/) | 4.12.0.88 | `site/cv2/LICENSE.txt`、`site/cv2/LICENSE-3RD-PARTY.txt` |
| [ONNX Runtime DirectML](https://pypi.org/project/onnxruntime-directml/1.24.4/) | 1.24.4 | `site/onnxruntime/LICENSE`、`site/onnxruntime/ThirdPartyNotices.txt` |
| [Microsoft DirectML](https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4) | 1.15.4 | `notices/DirectML-1.15.4/` 下的 `LICENSE.txt`、`LICENSE-CODE.txt`、`ThirdPartyNotices.txt` |
| [FlatBuffers](https://pypi.org/project/flatbuffers/25.12.19/) | 25.12.19 | `site/flatbuffers-25.12.19.dist-info/LICENSE` |
| [Packaging](https://pypi.org/project/packaging/25.0/) | 25.0 | `site/packaging-25.0.dist-info/licenses/` |
| [Protocol Buffers](https://pypi.org/project/protobuf/6.33.5/) | 6.33.5 | `site/protobuf-6.33.5.dist-info/LICENSE` |
| [SymPy](https://pypi.org/project/sympy/1.14.0/) | 1.14.0 | `site/sympy-1.14.0.dist-info/licenses/LICENSE` |
| [mpmath](https://pypi.org/project/mpmath/1.3.0/) | 1.3.0 | `site/mpmath-1.3.0.dist-info/LICENSE` |

`DirectML.dll` 来自 `onnxruntime-directml` 的 Windows wheel，位于 `site/onnxruntime/capi/`。它是 Microsoft DirectML 组件，受单独的软件许可协议约束。请连同相应原始声明一起保留。Microsoft DirectML 的二进制条款和该目录下的示例代码条款各自适用。

`runtime-sources.json` 列出 Python 发行包和各原始 wheel 的下载地址与 SHA-256。这里的散列针对上游压缩包。Windows 版另行配置了 `python312._pth` 本地搜索路径，保留许可声明，并剔除无关的测试图片。完整上游 wheel 还可能包含裁掉的测试数据或可选组件。开发者若从上游重建发布包，请沿用项目的发行筛选规则。
