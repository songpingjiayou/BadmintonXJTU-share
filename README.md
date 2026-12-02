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

仓库已包含实际的 `docs/user_config.json`。如需使用其他账号，编辑其中的 `username`（学校统一身份认证账号）和 `pwd`（密码）；也可复制 `docs/user_config.example.json` 创建自己的配置。模板默认选择创新港二号巨构（`103`）和 20:00–21:00，不启用邮件通知。`searchPwd` 仅供旧版手动校园卡支付流程使用；每日模式只处理零元场次。当前会话缓存依赖 Windows DPAPI，请在 Windows 下运行。

先在可交互终端完成登录验证和只读查询：

```powershell
.\.venv\Scripts\python.exe PlayBadminton.py --query --login --mfa sms
# 演练每日选场逻辑，不提交预约
.\.venv\Scripts\python.exe daily_book.py --dry-run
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
同一时段内，场号按数字从大到小选择，例如 **6 → 5 → 4 → 3 → 2 → 1**；首选和备选时段均使用此顺序。时间优先级保持不变：首选 20:00–21:00，备选从晚到早，上午不预约。接口返回的 `20:01–21:00` 同样归入 20 点首选时段，日志和状态记录为 `fallback=false`；实际提交仍使用接口原始场次。

当前本地版本已适配创新港二号巨构羽毛球场（场馆编号 `103`）。每日任务直接按北京时间当天日期加 2 天计算目标日期，每轮只请求该日期的库存接口，省去先读取日期页面的串行请求；手动查询仍可读取场馆页面的开放日期。

当前目标：每天北京时间 **08:40** 抢创新港二号巨构 **当天＋2天** 的场地，例如 11 月 28 日查询 11 月 30 日，11 月 29 日查询 12 月 1 日；首选 **20:00–21:00**。每轮首选不可用时立即尝试备选，不等待到第 10 轮。备选 **晚上优先（18:00 起），下午其次（12:00 起），上午一律排除**；备选按开始时间从晚到早排序，越晚越优先。只选尚未开始的零元空场。查场最多 **10 轮（包含首次查询）**，无空场时轮间等待约 **1 秒**，成功则立即结束。每天最多一片，已有该场馆同日有效订单则不再预约。日志记录允许选择的场地和时间、首选/备选数量、排除的上午场次数，以及实际提交的场地和时段。定时任务 08:35 启动，08:40 才刷新和提交；查场不以 08:42 为截止时间，第 10 轮完成后退出。此规则不自动取消此前已确认的上午订单。

登录阶段优先验证已保存的场馆会话；有效时直接使用，不重新走 CAS。**早间定时任务从 08:35 持续等待登录入口就绪，临时网络错误、HTTP 404/408/429/5xx 通常等待 2 秒重试，跨过 08:40 继续尝试到 08:42**，不再受普通登录的 6 次上限影响。早间单次网络超时通常为 5 秒；**08:39:50–08:40:10 缩短为 1 秒，失败后等待 0.5 秒**。请求超时设置和重试等待还会按下一阶段边界、08:40 放号时间截短，减少长时间等待导致的延误；HTTP 429 的 Retry-After 仍优先遵守。网络超时不是整条含重定向登录流程的硬性总耗时保证。登录成功后等待至 08:40 才查场、下单。查场临时错误也计入 10 轮上限，限流时遵循服务端的等待时间；不会在某一轮内部无限刷新。下单和支付不会按此规则自动重放。

普通登录诊断遇到网络断连、超时、HTTP 408/429/5xx 时最多尝试 6 次，间隔 2、4、8、8、8 秒，重试预算 90 秒；普通诊断不会重试 404。所有模式均遵循 429 响应要求的等待时间，超过任务期限则停止。密码拒绝、401/403 和短信验证要求不会自动反复尝试。交互验证码流程失败后也不会自动重新发送验证码。

日志记录登录请求接口（去掉查询参数）、HTTP 状态码、耗时和重试次数，不记录密码、票据、Cookie 或响应内容。`.local/login-status.json` 保存最终状态、尝试次数及脱敏错误，登录恢复成功后会更新旧的失败状态。缓存解密失败时保留原文件并尝试重新登录。

为减少放场后的串行请求，登录成功后尽量在 08:39:55 预检查已有订单（短超时、最多读取 100 条，达到分页上限或检查失败则不采用预检查结果）。放场时只复用 10 秒内的完整结果，否则提交前重新核对。当前查场响应中的场次状态和零元价格仅复用 1 秒，过期或缺失时重新查询，不取消价格核对。日志分别记录获取验证码、处理验证码、提交响应、下单后核实订单的耗时；收到预约成功响应与订单核对完成是不同时间点，不保证一秒内抢到。

预约响应同时记录脱敏后的业务码和业务提示。服务端明确返回 `result=0`、未创建订单时，立即进入下一轮实时查询，省去固定的 1 秒等待；不直接使用旧候选重放提交。无空场或临时查询错误时仍等待约 1 秒，限流遵循 Retry-After，总查询上限仍为 10 轮。响应不明确或提交出现异常时仍停止自动重放，并在状态文件保存时段、场地、异常类型和已获得的业务提示，供核对订单。2026-11-23 修复了旧代码中局部变量 `str` 覆盖内置函数、导致处理失败响应时崩溃的问题。

服务器明确返回“已被预订”或“已被预约”的场次，会按日期、时段、场号记录，在本次任务剩余轮次中排除；即使库存接口暂时仍显示空闲，也会改选下一片。相同场号的其他时段不受影响。通用网络错误不会被当作场地已占用。库存接口一次返回该日期所有场地，因此使用单次查询准备候选，不对同一库存重复并发查询；预约仍逐个提交，成功后立即结束。

HTTP 200 也可能是学校的 `errorpage.html`。登录阶段遇到此页或 OAuth 返回后场馆身份尚未就绪时，会继续等待到 08:42，并记录 `venue_error_page` 或 `venue_session_pending`；查场阶段遇到此类错误则计入 10 轮上限。页面明确提示限制预约、禁止预约、黑名单等情况，或认证提交后仍停留在 CAS 登录页时，会停止并要求人工核对，不会当成临时错误反复提交密码。

配置位于 `docs/user_config.json`；`venue_id` 为场馆编号，`venue_name` 为场馆名称。当前 `mode=1`、`date` 为空、`priority=["20"]`、`max_bookings=1`。仓库包含账号密码和邮箱配置。

每日运行使用 `daily_book.py`，Windows 任务名为 `BadmintonXJTU-Daily20`，通过 `run_daily.ps1` 启动。`install_daily_task.ps1` 在真实 Windows 用户下准备登录会话并注册每日任务。第一次运行应在可交互终端中完成所需验证；定时任务不能代替用户完成学校要求的短信验证。

```powershell
# 演练：登录并查询，不下单
.\.venv\Scripts\python.exe daily_book.py --dry-run
# 登录过期后重新验证
.\.venv\Scripts\python.exe daily_book.py --prepare --mfa sms
# 查看 Windows 定时任务
schtasks /Query /TN BadmintonXJTU-Daily20 /FO LIST /V
```

电脑需开机、联网并保持注册任务的 Windows 账号登录。设置了唤醒和禁止重复运行，不会在错过时间后补下单。会话用 Windows 当前用户的 DPAPI 加密存放在 `.local/`；登录失败记录在 `.local/login-status.json`，预约结果在 `.local/daily-state.json`，每次运行日志在 `.local/daily-*.log`。`confirmed` 才表示服务端订单已付款/确认，`needs_payment` 或 `needs_check` 需到 App 中核对。每日任务只处理零元场次、最多一单，不发送旧配置中的通知邮件。收费场次会停止处理。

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

