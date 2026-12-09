# BadmintonXJTU

西安交通大学羽毛球场查询与预约脚本，当前版本包含创新港二号巨构场馆适配、CAS 登录、Windows 会话缓存和每日定时预约。

## 新用户快速开始（Windows）

安装 Python 3.10 或更新版本和 Git，在 PowerShell 中运行：

```powershell
git clone https://github.com/songpingjiayou/BadmintonXJTU-share.git
cd BadmintonXJTU-share
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

仓库已包含实际的 `docs/user_config.json`。如需使用其他账号，编辑其中的 `username`（学校统一身份认证账号）和 `pwd`（密码）；也可复制 `docs/user_config.example.json` 创建自己的配置。模板保留旧版查询参数，当前每日模式直接尝试18:01–19:00，不启用邮件通知。`searchPwd` 仅供旧版手动校园卡支付流程使用。当前会话缓存依赖 Windows DPAPI，请在 Windows 下运行。

先在可交互终端完成登录验证和只读查询：

```powershell
.\.venv\Scripts\python.exe PlayBadminton.py --query --login --mfa sms
# 演练每日选场逻辑，不提交预约
.\.venv\Scripts\python.exe direct_book.py --dry-run
```

需要启用每日真实预约时，在本机 PowerShell 中执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install_daily_task.ps1
```

此命令先准备登录会话，再注册每日 08:35 启动、08:40 查询和提交的 Windows 任务。电脑需开机、联网并保持该 Windows 用户登录。短信验证码由本人输入；每位使用者都需用自己的账号完成验证。

仓库包含实际账号配置。`.local/` 中绑定当前 Windows 用户的会话、诊断数据、日志及虚拟环境属于本机运行文件，不随项目代码上传；在其他电脑上需重新安装依赖并完成登录验证。

离线测试（不登录、不下单）：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

## 项目说明
Git版本首选 **18:01–19:00**，本机部署首选 **19:01–20:00**，其他预约逻辑相同：首选均明确失败后，按时间从晚到早尝试其他时段，上午不选；同一时段场号从大到小，例如 **6 → 5 → 4 → 3 → 2 → 1**。成功一单后立即结束。本机入口位于被Git忽略的 `.local/direct_book_local.py`，不随仓库上传。

场馆为创新港二号巨构羽毛球场（`103`），目标日期为北京时间当天加2天。登录成功后一次读取目标日期的首选和备选场次编号，不按空闲或已订状态筛选，也不读取或判断价格；管理预留、不可选场次不作为候选。取号仍使用平台的库存接口，接口未提供编号时无法凭空提交。若登录晚于08:40，或取号请求跨过08:40，首次提交也会相应推迟。

每日任务08:35启动，尽量在08:40前完成登录和取号。08:40开始按场号倒序尝试首选，均明确失败后按从晚到早顺序尝试备选；没有首选编号时直接使用备选。每个日期、时段、场号组合最多尝试一次，尝试间不查询是否空闲，也不等待1秒。成功一单后向服务器确认订单并结束。本地已有同日同场馆的提交中、已确认或结果不明记录时阻止重复提交。不会自动取消已有订单。

登录阶段优先验证已保存的场馆会话；有效时直接使用，不重新走CAS。早间临时错误通常等待2秒重试，登录截止08:42。单次网络超时通常为5秒，08:39:50–08:40:10缩短为1秒，失败后等待0.5秒；仍遵守服务器Retry-After。取号只发一次请求，失败则记录并停止，不猜测或沿用其他日期的编号。下单和支付不按登录重试规则重放。

普通登录诊断遇到网络断连、超时、HTTP 408/429/5xx 时最多尝试 6 次，间隔 2、4、8、8、8 秒，重试预算 90 秒；普通诊断不会重试 404。所有模式均遵循 429 响应要求的等待时间，超过任务期限则停止。密码拒绝、401/403 和短信验证要求不会自动反复尝试。交互验证码流程失败后也不会自动重新发送验证码。

日志记录登录请求接口（去掉查询参数）、HTTP 状态码、耗时和重试次数，不记录密码、票据、Cookie 或响应内容。`.local/login-status.json` 保存最终状态、尝试次数及脱敏错误，登录恢复成功后会更新旧的失败状态。缓存解密失败时保留原文件并尝试重新登录。

下单前不远程查询已有订单，也不复查库存。取号仅校验日期、场馆和编号完整性，价格字段不参与判断。保留本地提交状态，但不核对App中手动产生的订单。付款流程维持原状：仅在服务端确认待付款订单金额为零时自动确认，非零待付款订单记为 `needs_payment`。预约仍须完成网站要求的验证；本次模式调整不修改验证码处理代码，也不保证服务器响应速度或预约成功。

预约响应记录脱敏业务码和提示。明确失败时尝试下一个准备好的场次；超时或响应不明确时记录实际时段、场号及 `uncertain` 并停止，避免重复下单。全部候选失败时记为 `not_booked`；没有任何允许时段的场次编号时为 `no_target_slot`；取号异常为 `preparation_failed`。备选成功时记录实际时间及 `fallback=true`。

每个日期、时段、场号组合只尝试一次，同一场号的其他时段可继续作为备选。不并发提交多个订单，不会先多订再自动取消。

HTTP 200也可能是学校错误页。登录阶段的临时错误会持续等待，明确限制预约、禁止预约或认证拒绝则停止；取号阶段必须取得有效场次列表，否则不提交订单。

账号和场馆配置位于 `docs/user_config.json`，按用户要求一并上传。Git版首选18:01–19:00，本机版首选19:01–20:00，均使用当天＋2天并保留相同备选规则；配置中的旧版 `mode`、`date`、`priority` 不控制此模式。

每日运行使用 `direct_book.py`，Windows任务名仍为 `BadmintonXJTU-Daily20`，通过已更新的 `run_daily.ps1` 启动。`daily_book.py --prepare` 仍用于交互准备登录会话；定时任务不能代替用户完成学校要求的短信验证。

```powershell
# 演练：登录并读取首选和备选场次编号，不下单
.\.venv\Scripts\python.exe direct_book.py --dry-run
# 登录过期后重新验证
.\.venv\Scripts\python.exe daily_book.py --prepare --mfa sms
# 查看 Windows 定时任务
schtasks /Query /TN BadmintonXJTU-Daily20 /FO LIST /V
```

电脑需开机、联网并保持注册任务的 Windows 账号登录。设置了唤醒和禁止重复运行，不会在错过时间后补下单。会话用 Windows 当前用户的 DPAPI 加密存放在 `.local/`；登录失败记录在 `.local/login-status.json`，预约结果在 `.local/daily-state.json`，每次运行日志在 `.local/daily-*.log`。`confirmed` 才表示服务端订单已付款/确认，`needs_payment` 或 `needs_check` 需到 App 中核对。每日任务成功一单后结束，不发送旧配置中的通知邮件。取号阶段不判断价格。

Windows 下运行只读查询：

```powershell
.\.venv\Scripts\python.exe PlayBadminton.py --query
```

可用 `--date YYYY-MM-DD` 临时指定查询日期。直接运行 `PlayBadminton.py` 或 `thread.py` 均只查询，不提交预约、支付或发送邮件。

新版 App 登录已改用分享链接中的 OAuth 授权入口，跳转学校统一身份认证 CAS，使用学校公钥加密密码，并按服务端要求完成二次验证。登录、短信验证及登录后的空场查询已实测通过；真实预约、滑块验证和支付尚未实测。

验证登录并查询（在可交互终端中输入收到的短信验证码）：

```powershell
.\.venv\Scripts\python.exe PlayBadminton.py --query --login --mfa sms
```

可将 `sms` 改为 `email` 使用邮箱验证。验证码不写入配置和日志，成功登录的会话用 Windows 当前用户加密保存以供后续运行复用。显式运行以下命令才启动旧的手动预约入口：

```powershell
.\.venv\Scripts\python.exe thread.py --book --mfa sms
```

真实预约沿用原项目的预约和支付逻辑。当前 `mode=2` 在预约成功后提示输入 `OK` 才调用支付；配置中的校园卡查询密码和邮件配置没有随登录密码一并更改，请按自己的需要核对。旧版移动交大密码接口已失效，不再使用。

查询结果仅代表接口返回的可用状态，最终是否允许预约以服务端校验为准。定时模式 `mode=1` 使用北京时间及配置中的 `release_time`（默认 08:40），扫描模式只查询指定场馆。

以下为原项目说明（部分接口和运行说明已过时）。

本项目为西安交通大学兴庆校区羽毛球场馆预约脚本，提供全局扫描、单日扫描、定时抢场三种功能。

This project can reserve badminton venues in Xingqing Campus of XJTU, and provide two basic functions: global scanning and timing competition.

## 环境配置
项目依赖库已打包好，执行`pip3 install -r requirements.txt`可快速添加依赖项

## 参数设置
所有参数集成在 `docs/user_config.json` 配置文件中，仓库已包含实际配置。使用其他账号时，可从[配置模板](docs/user_config.example.json)复制创建，按以下格式填写帐密、查询密码、预约偏好等信息。

工作模式
1. mode = 0 全局扫描  
2. mode = 1 抢场（只查看第五天场地） 
3. mode = 2  单日扫描,指定场地




```json
//文件不能有中文注释,此处注释只为帮助规范数据格式
{
  "username":"****",
  "pwd":"******",
  "searchPwd":"******", //六位校园卡查询密码
  "priority":["19","18","20","10","11","15","16","09"], //按24h制表示的小时优先级列表,20表示预约20；00——21:59的场地
  "emailConfig":[
    {
      "from":"******@qq.com",
      "to":"*****@qq.com",
      "smtpServer":"smtp.qq.com",
      "port":"****",
      "AuthorizationCode":"******" //stmp服务授权码
    }
  ],
  "mode":0, //工作模式
  "floor": "41", //41为1楼，42为三楼
  "isEmail": 1,
  "date":"" //在模式2下必须指定日期，格式为2023-01-01
}
```
Note:可在[PlayBadminton.py](PlayBadminton.py)中更改运行逻辑以进行细粒度的设置。
## RUN
 1. nohug. Linux 执行``nohug python -u thread.py``即可后台运行
 2. tmux后台运行. 

 ## 结果示例
 <img src="https://www.notion.so/image/https%3A%2F%2Fs3-us-west-2.amazonaws.com%2Fsecure.notion-static.com%2Fed88453c-82b1-4f40-85a8-5b60cf16f364%2FUntitled.png?table=block&spaceId=d7dc1ab1-646a-42b9-a1f8-81af0a705957&id=24945a1d-e2a3-470b-8d1d-13b85d75bfd2&width=2000&userId=be755080-78ce-4748-92c4-807604f56b10&cache=v2" alt = "结果显示" width="50%" style="margin:0 auto"/>

## 分支说明
- **Linux版本**：推荐使用linux-release分支，需要部署在服务器上
- **Win版本**：mobiledev分支基于移动端接口，注意程序运行期间需要确保userToken不变，因此程序运行后手机端需要重新登录（Win版本需要电脑24小时不停机，由于实用性问题已放弃维护）
- dev分支基于网页版接口，但2022.9版本由于学校接口变更，该版本已废弃


## 文件地图
```bash
.
├── PlayBadminton.py
├── README.md
├── SpiderAgency.py
├── docs
│   ├── DevLog.md
│   └── user_config.json
├── requirements.txt
├── thread.py
├── tree.txt
└── yzm
    ├── analysis.ipynb
    ├── getMouse.py
    └── slider_yzm.py
```   
## 注意事项
本程序仅供学习交流使用，切勿用于商业用途！

如果觉得不错，麻烦点个star支持一下吧
---
@Copyright Ton

