# AI线路助手

独立于代理软件的 macOS 小工具（**1.8.0**）：

- **当前线路检测**：不分代理软件（Surge、OK云、Clash Verge、Clash-Neo、RenoVPN 或其他程序都行），识别系统代理指向的本机端口、虚拟网卡（TUN）或整机 VPN；经当前线路检测出口 IP、国家城市、运营商与 ASN、线路类型（家宽 / 机房 / 移动 / 商业）、ProxyCheck 风险分、延迟和下载速度，并检查不读系统代理的程序从哪里出网。每 30 分钟、网络变化或换代理软件后自动复查出口，变化或风险偏高时发系统通知。
- **Claude 守卫**：与代理软件无关——LuLu 只放行 Claude 各组件连本机代理端口，代理断开或换软件时 Claude 只会断网；无代理、仅开 TUN/VPN 未开系统代理或多程序同时接管路由时提示。处理向导支持为已安装的代理内核（OK云、Clash Verge、Clash-Neo）经 LuLu 官方窗口补齐禁止直连 Anthropic 官方地址段的拒绝规则。
- **LuLu 程序级拦截（可选）**：安装包内附 LuLu 4.5.7 官方原版镜像；已安装 LuLu 时，可经 LuLu 官方窗口补齐 Claude 组件与代理内核的拒绝规则。

## 系统要求

- Apple 芯片 Mac，macOS 14 或以上
- 任意代理软件 / VPN（不再绑定特定客户端）
- 可选：LuLu 4.5.5 / 4.5.6 / 4.5.7

## 下载与安装

1. 在 [Releases](../../releases) 下载最新的 `AI-Route-Helper-<版本>-AppleSilicon-macOS14.zip`。
2. 解压，把 `AI线路助手.app` 拖进「应用程序」。从旧版升级时直接替换即可，辅助功能授权、通知和开机启动设置都会保留。
3. 双击打开。程序已用 Developer ID 签名并经 Apple 公证，不需要右键打开或改安全设置。

可选：核对下载文件完整性（结果应与 Release 页给出的 SHA-256 一致）：

```bash
shasum -a 256 ~/Downloads/AI-Route-Helper-*-AppleSilicon-macOS14.zip
```

自带独立 Python / PyYAML / mihomo，不需要安装 Xcode、Homebrew 或 Python。

## 首次使用

1. 打开你要用的代理软件，启动后在主界面点击「检测当前线路」，查看接管程序、出口 IP、线路类型、风险分、延迟与速度。
2. 需要 Claude 防护时进入守卫页或「处理向导」，按提示完成检测、私密备份与 LuLu 规则补齐（之前写进 Surge 的 Claude 防护规则会保留不动，1.8.0 起不再依赖或改写 Surge / Clash 配置）。
3. 只有使用「LuLu 自动补规则」时才需要授予辅助功能权限；通知权限用于出口与防护变化提醒。

## 隐私

- 不收集、不上传任何数据；没有账号、统计或遥测。
- 当前线路检测与出口监测只访问固定地址：`api.ipify.org`、`proxycheck.io`、`ip-api.com`、`www.gstatic.com`、`speed.cloudflare.com`，不连接 Claude，不使用 Cookie 或 API 密钥；配置备份只保存在本机（目录 0700、文件 0600）。
- 只读取已知代理软件配置里的端口和开关来识别接管程序，不读取节点、订阅或账号。

## 限制

- 没开 TUN/VPN 时，“其他程序的出口”一步会直连查询 IP，使 `ipify` / `ProxyCheck` / `ip-api` 看到当前直连出口 IP（仅返回 IP 信息）。
- IP 风险分来自 ProxyCheck（线路类型以 ProxyCheck 为准、`ip-api` 作第二意见），不是账号安全评分。
- 守卫显示的是本机配置与规则核验结果，未做连接 Claude 的实测，不能据此声称「零 IP 泄露」。Claude 用到的第三方 CDN/统计域名、浏览器 WebRTC/IPv6 等仍需你自行确认。

## 第三方组件

| 组件 | 许可 | 说明 |
|---|---|---|
| [mihomo](https://github.com/MetaCubeX/mihomo) v1.19.33 | GPL-3.0 | 独立子进程，仅用于离线校验与内置运行支持；同版本源码随包提供 |
| [LuLu](https://github.com/objective-see/LuLu) 4.5.7 | GPL-3.0 | 可选组件，官方原版签名镜像，不静默安装；同版本源码随包提供 |
| [python-build-standalone](https://github.com/astral-sh/python-build-standalone) 3.12 | PSF | 内置运行时 |
| [PyYAML](https://github.com/yaml/pyyaml) 6.0.3 | MIT | |

许可全文与源码位于 `AI线路助手.app/Contents/Resources/licenses/`（右键 App →「显示包内容」）。

## 签名

Developer ID Application: Zhongfei Liu (X8M9HQLYKS)，已经 Apple 公证。

本仓库只用于发布安装包和说明。
