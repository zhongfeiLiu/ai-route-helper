# AI线路助手 1.3 (build 4) 历史源码

本目录归档本机 AI 线路助手 1.3/build 4 源码快照。历史安装包见 [v1.3-build4-historical](https://github.com/zhongfeiLiu/ai-route-helper/releases/tag/v1.3-build4-historical)。本版仅支持 Surge；Clash Verge Rev 用户请使用较新版本。

## 内容

- `work/ai-route-helper/`：SwiftUI 应用、Python 后端、测试、图标和原始构建脚本。
- `work/surge-ai-panel/`：原构建脚本使用的 Surge 检测脚本及风险测试。
- `SOURCE-SHA256.txt`：归档源码和图标的校验值，文件内容与本机历史快照一致。
- `packaging/`：历史安装包构建入口。在临时副本中补上内置 Python 的启动路径和离线包验证入口，保留 `work/` 中的原始源码。

源目录保留了构建脚本预期的相对路径。测试方式：

```bash
cd work/ai-route-helper
python3 -m unittest discover -s backend -v
node ../surge-ai-panel/test-risk.cjs
```

原始构建需要 Apple 芯片 Mac、macOS 14+ 和 Xcode 命令行工具。`build.sh` 会覆盖 `$HOME/Applications/AI线路助手.app`，并生成 ad-hoc 签名构建。可下载的历史应用包使用独立的 `packaging/build_distribution.py` 构建，内置 Python，不需要用户安装开发工具。

原构建脚本还需要 Objective-See 官方 [LuLu 4.5.5](https://github.com/objective-see/LuLu/releases/tag/v4.5.5) 镜像。本源码分支不包含该二进制依赖；在本目录运行以下命令准备依赖，再运行原构建脚本：

```bash
mkdir -p work/lulu-install
curl --fail --location 'https://github.com/objective-see/LuLu/releases/download/v4.5.5/LuLu_4.5.5.dmg' -o work/lulu-install/LuLu_4.5.5.dmg
printf '%s  %s\n' 'c84c94912405eb852753fc3b51d79ad816d94c6b3b5aec4db4daf2eb8f357597' 'work/lulu-install/LuLu_4.5.5.dmg' | shasum -a 256 -c -
cd work/ai-route-helper
./build.sh
```

LuLu 按 GPL-3.0 授权，其对应源码及许可证见[官方 v4.5.5 源码](https://github.com/objective-see/LuLu/tree/v4.5.5)。

未归档 `.claude`、运行快照、扫描日志、缓存或编译二进制。本历史快照未为助手自有代码附加开源许可证。
