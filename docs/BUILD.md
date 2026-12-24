# 开发与打包

## 从源码运行

环境为 Windows x64、CPython 3.12 x64。以下命令在源码根目录用 PowerShell 执行。如已发布 Windows 版，普通用户可直接下载 Releases 中的 ToneMatch-4.2.2-Windows-x64-Public.zip。

1. 解压已校验的同版本公开 Windows 包。找到与 ToneMatch.exe 同级的 models 文件夹。把其中的 parts.onnx 复制到源码的 models 下，保留原有许可说明。核对 [模型 SHA-256](../models/NOTICE.txt)。模型和运行环境不进 Git 仓库。
2. 用锁定版本构建单独的开发环境。首次安装依赖需要 PyPI 或自备 wheel 目录。运行时不需要在线安装。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-win.txt
Get-FileHash .\models\parts.onnx -Algorithm SHA256
.\.venv\Scripts\python.exe -B -X utf8 check_ai.py
.\.venv\Scripts\python.exe -B -X utf8 start.py
```

如需只启动服务可给 start.py 加 --no-browser。启动入口为 start.py，界面和像素处理在 editor.html。车辆识别见 parts.py 和 contours.py，材料选择与特写处理见 materials42.py 和 closewheel.py。法线推理见 normals.py，缺少可选权重时可继续曲线布光。准备开发环境前请阅读 [系统组件说明](../THIRD_PARTY_RUNTIME.md)。

## 从同版本运行环境生成 Windows 包

请从 [NuGet](https://www.nuget.org/api/v2/package/Microsoft.Web.WebView2/1.0.3719.77) 预先保存官方 1.0.3719.77 SDK 包为 D:\SDK\WebView2.nupkg。构建脚本会检查原包校验值并仅提取编译需要的头文件及 x64 加载器。使用 Python 3.12 和 [Zig 0.14.1](https://ziglang.org/download/) 的完整发行目录。把示例路径替换成本机路径。base 指向解压出的、能看到 ToneMatch.exe 的文件夹。输出路径须为新的 ZIP 文件。源码和 Windows 包分开生成。

```powershell
py -3.12 -m pip install cryptography==50.0.0
py -3.12 -B tools/package.py --source --output dist/ToneMatch-4.2.2-Source-Clean.zip
py -3.12 -B tools/package.py --base D:\Tools\ToneMatch-4.2.2 --zig D:\Zig\zig.exe --sdk D:\SDK\WebView2.nupkg --output dist/ToneMatch-4.2.2-Windows-x64-Public.zip
Get-FileHash .\dist\ToneMatch-4.2.2-Windows-x64-Public.zip -Algorithm SHA256
```

- 构建器在空目录里组装文件。它按 tools/runtime.sha256 核对运行库，从已解压的同版本发行包取已锁定的依赖和车辆权重，并从 native 目录重新编译两个 x64 启动程序。无需复制已有的 EXE。命令不会扫描工作盘或递归复制整个项目。
- 源码可以独立编辑和开发。上述打包流程需要同版本运行环境作为输入，不会从零转换上游模型。runtime-sources.json 列出了上游 Python 和 wheel，不能直接把完整开发环境打进发行包。
- 为避免引入本地素材，新增源码文件时同时维护 tools/package.py 与 .gitignore 的白名单。网页上传不依赖 .gitignore，只上传专门生成的源码包解压后的内容。请检查 HTML 内嵌数据以及二进制资源。
- 本地服务仅监听 127.0.0.1，编辑器页面限制为同源连接。local_only.py 拒绝 Python 套接字主动连接。进程内限制不能替代操作系统隔离，也不能控制浏览器、系统服务或原生组件。需要严格隔离时请在符合机构要求的离线环境运行。
- 发布前用干净目录在 Windows 10/11 x64 上运行 Check.cmd，确认 PASS。依次检查空工作区、双图导入、R、M、蒙版微调、导出 16 位 PNG、CPU.cmd，以及关窗退出。只用获准的测试数据。发布资产应来自构建器，不要再压缩实际工作目录。


## Windows 署名和完整性检查

构建 Windows 版需要 cryptography，普通运行和只打源码包时无需安装它。可从 4.2.1 或 4.2.2 公开包中取锁定的运行库、图标和分割权重。开发和编译逻辑均提供可读源码。请运行 tools/package.py 生成新目录，避免在现有发行目录直接修改。

- editor.html 内的 tmCreditPayload 是公开作者信息。构建器只对暂存目录中的这条记录做三次 AES-256-GCM 认证加密。三份随机密钥材料分置在两个 EXE 的资源中，每层使用新的随机数和独立的认证上下文，最外层的密钥还绑定启动脚本与许可文件的内容。运行时由本机读取，无需账号或密码。离线运行所需的材料都在包里，用户能看到显示内容。开发版使用同样的三层封装，便于审查和独立运行的材料随源码一起提供。native/version.py 的 open_record 读取公开记录，source_record 生成开发版记录。内容仅限于 README 里公开的两个账户、下载链接和免费说明。不要把秘密或用户数据放入记录中。
- Windows 两个入口均核对 editor.html、start.py 和 LICENSE 的 SHA-256。桌面启动器还核对 runtime/tmhost.exe。修改这些文件后需以源码重新构建 Windows 包。这项检查只覆盖指定文件，不能证明发布者身份，也无法阻止重新编译。
- 每次打包密钥和随机数都会变化，完整包的哈希也会变化。发布时请在独立可信渠道列出实际 ZIP 的 SHA-256。许可条款见 LICENSE。

## 品牌资源

源码只包含绘制黄色 04 图标的脚本。用同版本 Windows 包构建时，默认从该包取经 SHA-256 核对的 brand/ToneMatch.ico。如需从头生成，在安装 Node.js 24 和 sharp 0.35.6 的独立构建目录运行 node brand/compile-icon.cjs。生成后优先使用本地文件，同样校验。图标有 17 档尺寸，构建器将各尺寸嵌入主程序。直接运行源码时图标可选。桌面快捷方式和窗口的 AppUserModelID 均为 ToneMatch.Desktop.Editor。

Windows 验收请检查文件管理器、桌面、窗口标题、Alt+Tab、运行中和固定后的任务栏图标，并将窗口在不同 DPI 的显示器之间移动。确认原生模式下可选文件、拖入图片、导出并关闭。Browser.cmd 是独立的兼容路径，显示由浏览器管理的任务栏项。
