# Lộ trình triển khai Docker UI

Tài liệu này chia việc triển khai [REQUIREMENTS.md](../REQUIREMENTS.md) thành các giai đoạn lớn. Mỗi giai đoạn bàn giao được một phần chạy được, có test và qua CI. Khi xong một mục, đánh dấu `- [x]` ngay trong file này.

Tiêu chí xong chung cho mọi giai đoạn:

- ruff, pylint và mypy không còn lỗi.
- `uv run python -m unittest` qua.
- CI (`ci.yml`) xanh trên pull request.
- Log không chứa mật khẩu, token, khóa TLS, khóa SSH hay biến môi trường của container.

## Quyết định kỹ thuật xuyên suốt

| Chủ đề | Quyết định | Lý do |
|---|---|---|
| Phụ thuộc | Dependency chính: `docker`, `podman`. Group `gui`: `PyGObject`. Group `dev`: ruff, pylint, mypy, pre-commit, pyinstaller. | CI chạy `uv sync --frozen --group dev` mà không cần GTK. Build và chạy thật dùng thêm `--group gui`. |
| Ranh giới GTK | `model.py`, `service.py`, `runtime/`, `settings.py`, `logging_config.py` và phần tính toán của `polling.py` không import `gi`. | Test chạy được mà không mở cửa sổ, đúng yêu cầu CI. |
| Runtime | `runtime/base.py` định nghĩa ABC `ContainerRuntime`, các DTO `@dataclass(frozen=True)` và exception chung: `NotFound`, `InUse`, `PermissionRequired`, `Unsupported`. Có thêm `FakeRuntime` cho test. | Service chỉ phụ thuộc một interface. `docker.py` và `podman.py` là hai strategy. |
| API thiếu trong podman-py | Gọi REST libpod qua API client của podman-py. Phần này vẫn nằm trong `runtime/podman.py`. | Giữ `runtime` là chỗ duy nhất chạm SDK. |
| Lưu trữ | Profile connection, registry và settings lưu thành JSON ở `$XDG_CONFIG_HOME/docker-ui/`. Ghi atomic, quyền 0600. | File thực thi đơn không cài được schema GSettings. Dùng thư viện chuẩn. |
| Bí mật | Mật khẩu và token registry lưu bằng libsecret (`gi.repository.Secret`), sau interface `SecretStore`. Test dùng bản in-memory. TLS và SSH chỉ lưu đường dẫn file. | Không ghi bí mật vào JSON hay log. |
| Polkit | Khởi động và dừng runtime mức hệ thống bằng `org.freedesktop.systemd1.Manager.StartUnit/StopUnit` qua Gio D-Bus, với cờ `ALLOW_INTERACTIVE_AUTHORIZATION`. Rootless đi qua session bus của user. | GNOME Shell tự hiện hộp thoại Polkit. Ứng dụng không dựng dialog mật khẩu. |
| Thông báo | Gọi `org.freedesktop.Notifications` qua Gio D-Bus. `Notifier` chọn toast khi cửa sổ đang focus và thông báo hệ thống khi không, đồng thời tôn trọng setting tắt thông báo. | Cách này không cần file `.desktop` đã cài. Mỗi sự kiện chỉ đi một kênh. |
| Tác vụ nền | `BackgroundTaskRunner` dùng `concurrent.futures.ThreadPoolExecutor` và đưa kết quả về main thread bằng `GLib.idle_add`. Runner ghi log lúc bắt đầu, xong và lỗi, và hủy được khi thoát. | Đúng mô hình threading của GTK. |
| Biểu đồ | `ui/charts.py` vẽ bằng `Gtk.Snapshot` hoặc Cairo, lấy màu từ `Adw.StyleManager`. Phần tính tỉ lệ và trục là hàm thuần. | Theo theme hệ thống. Phần logic test được. |
| Terminal | `Vte.Terminal` bản GTK 4 (Vte 3.91), nối hai chiều với socket exec của SDK qua `feed()` và tín hiệu `commit`. Đổi kích thước bằng `exec_resize`. | Không phụ thuộc CLI `docker` hay `podman`. |
| App shell | Tự cài `org.kde.StatusNotifierItem` và `com.canonical.dbusmenu` bằng `Gio.DBusConnection.register_object`, rồi đăng ký với `org.kde.StatusNotifierWatcher`. | Không dùng AyatanaAppIndicator3 (GTK 3) hay libayatana-appindicator-glib (menu `org.gtk.Menus`). |

## Tổng quan các giai đoạn

| # | Giai đoạn | Kết quả chính | Mục trong REQUIREMENTS |
|---|---|---|---|
| 0 | Khởi tạo repo | REQUIREMENTS, ROADMAP và `.gitignore` trên `main` | — |
| 1 | Nền dự án và tooling | `pyproject.toml`, `uv.lock`, lint và type check, pre-commit, `ci.yml`, log, settings | Công nghệ, Quy tắc coding, §12 Log, CI/CD |
| 2 | Lớp runtime | Interface chung, adapter Docker và Podman, phát hiện runtime | §3, Code structure |
| 3 | Connection (lõi) | Model, store, service, Polkit/systemd | §2.2, §3 |
| 4 | Khung UI và polling | Cửa sổ, sidebar, tab, poll, tác vụ nền, thông báo, list base, biểu đồ, dialog Connection | §2.1, §2.3, Kỹ thuật nâng cao |
| 5 | Registry và Image | CRUD registry, pull, tag, rebuild metadata, xóa, xem, sao chép | §4, §5 |
| 6 | Container | Spread và compose mode, tạo, dừng, xóa, xem (Overview, Statistics, Terminal) | §6 |
| 7 | Volume | Tạo, xem, xóa, prune, export, import, sao chép | §7 |
| 8 | Network | Tạo, sửa DNS, xem, gắn và gỡ container, xóa, prune | §8 |
| 9 | System | Biểu đồ dung lượng, stream sự kiện, prune | §9 |
| 10 | App shell và Settings | Icon top bar, vòng đời cửa sổ, dialog cài đặt, autostart | §10, §11 |
| 11 | Đóng gói và release | PyInstaller onefile, `release.yml` | Development |
| 12 | Hoàn thiện và v0.1.0 | Rà HIG và accessibility, soát log, README, smoke test, phát hành | Toàn bộ |

Thứ tự này đi từ lõi không cần GTK (giai đoạn 1–3) sang khung UI (4), rồi tới từng resource (5–9). Từ giai đoạn 5, mỗi resource đi theo cùng một mẫu: `model.py` → `service.py` kèm test → `view.py`.

## Chi tiết từng giai đoạn

### Giai đoạn 0. Khởi tạo repo

- [x] Đưa `REQUIREMENTS.md` lên repo.
- [x] Thêm `docs/ROADMAP.md` và `.gitignore`.

### Giai đoạn 1. Nền dự án và tooling

Mục tiêu: có bộ khung chuẩn để mọi giai đoạn sau chỉ cần thêm code.

- [x] Tạo dự án bằng `uv init --package` theo src layout `src/docker_ui`, `requires-python = ">=3.13"`, entry point `docker-ui`.
- [x] Tạo các dependency group `dev` và `gui` bằng `uv add`, rồi commit `uv.lock`. (`gui` được thêm bằng `uv add --frozen` vì PyGObject/pycairo không có wheel Linux sẵn trên máy dev này; `uv sync --group dev` đã xác nhận không build nhóm `gui`.)
- [x] Cấu hình ruff, pylint và mypy (strict, hạn chế `Any`) trong `pyproject.toml`.
- [x] Viết `.pre-commit-config.yaml`: hook chung (trailing-whitespace, end-of-file-fixer, check-yaml, check-toml, check-added-large-files, check-merge-conflict, mixed-line-ending), ruff, ruff-format, mypy, pylint, unittest.
- [x] Viết `.github/workflows/ci.yml`: chạy trên PR vào `main` và push lên `main`, gồm setup-uv, Python 3.13, `uv sync --frozen --group dev`, ruff (lint + format), pylint, mypy và `unittest`.
- [x] `logging_config.py`: đường dẫn `$XDG_STATE_HOME` (chỉ nhận đường dẫn tuyệt đối, nếu không thì dùng `~/.local/state`), thư mục 0700 và file 0600, `RotatingFileHandler` 5 MiB với 3 bản cũ, timestamp có múi giờ, mức INFO, báo lỗi một lần khi không mở được file, hook `sys.excepthook`.
- [x] `settings.py`: ba mục `run_in_background` (mặc định bật), `autostart` (tắt), `notifications` (bật), lưu JSON và ghi log khi đổi.
- [x] `__main__.py` và `__init__.py` (có `__version__`).
- [x] Test cho `logging_config` và `settings` (25 test, `ruff`/`pylint` 10.00/10/`mypy` đều sạch).

### Giai đoạn 2. Lớp runtime

Mục tiêu: một interface chung cho Docker và Podman, cả rootless lẫn rootful.

- [x] `runtime/base.py`: ABC `ContainerRuntime`, các DTO, `Endpoint`, và hệ exception. Giai đoạn này chỉ gồm thao tác đọc; thao tác thay đổi resource được thêm vào interface ở giai đoạn của resource đó (5–9).
- [x] `runtime/docker.py`: adapter Docker SDK, ánh xạ `docker.errors.*` sang exception chung.
- [x] `runtime/podman.py`: adapter podman-py, gọi thẳng REST libpod cho stats và stream sự kiện.
- [x] `runtime/factory.py`: tạo runtime từ endpoint `unix://`, `tcp://` (TLS chỉ với Docker) và `ssh://` (có identity).
- [x] `runtime/ssh_tunnel.py`: chuyển tiếp socket bằng `ssh -L`, giữ nguyên việc kiểm tra host key.
- [x] `runtime/detect.py`: dò socket và unit systemd của Docker, Podman.
- [x] `FakeRuntime` cho test, cùng test cho phát hiện runtime và ánh xạ lỗi.
- [x] Spike podman-py (kết quả ở mục Rủi ro).

Chưa kiểm với daemon thật: Podman (mới test bằng server libpod giả), SSH tới máy khác, TCP/TLS, và `container_stats` khi có container đang chạy. Để lại cho smoke test ở giai đoạn 12, hoặc sớm hơn khi có môi trường.

### Giai đoạn 3. Connection (lõi)

- [x] `connection/model.py`: `Connection` với các trường id (uuid4), name, description, runtime, mode, endpoint, tls, identity, autostart, autoconnect, enabled. Tên hiển thị tự sinh khi `name` trống. Validate endpoint (TLS chỉ cho TCP, SSH chỉ khi runtime hỗ trợ).
- [x] `connection/store.py`: đọc và ghi JSON. Profile do phát hiện tự động không bị thêm trùng.
- [x] `connection/service.py`: thêm, sửa, xóa, bật và tắt, kết nối, lấy `info`, autoconnect khi runtime sẵn sàng. Log ghi id, tên, runtime, mode và endpoint, không ghi bí mật.
- [x] `SystemdUnitController`: start và stop unit qua D-Bus, có Polkit cho mức hệ thống. Kết quả được cấp hoặc bị từ chối được ghi log, và thao tác dừng khi người dùng từ chối.
- [x] Test: model, store, service (dùng `FakeRuntime`), controller (mock D-Bus).

### Giai đoạn 4. Khung UI và polling

- [x] `app.py`: `Adw.Application` id `io.github.vuongquochung.docker-ui` (GApplication bắt buộc id có dấu chấm; tên file và SNI vẫn là `docker-ui`), nối settings, log và poll. App shell làm ở giai đoạn 10.
- [x] `ui/window.py`: `AdwApplicationWindow`, `AdwToolbarView`, header bar đổi control theo tab, kích thước tối thiểu, và breakpoint để sidebar thành một trang có nút quay lại.
- [x] `ui/connection_sidebar.py`: nút vuông 48×48 hiện hai chữ cái đầu, tooltip tên đầy đủ, đánh dấu connection đang chọn, nút thêm ở cuối.
- [x] `ui/resource_tabs.py`: `AdwViewStack` cùng `AdwViewSwitcher` cho 6 tab.
- [x] `polling.py`: `timeout_add_seconds`, mỗi view chỉ một lượt đang chạy (bỏ nhịp khi lượt trước chưa xong), dừng khi cửa sổ ẩn hoặc rời tab, hủy khi đổi connection, giữ state cũ khi lỗi và ghi log lỗi một lần mỗi chuỗi.
- [x] `BackgroundTaskRunner` và `Notifier` (toast hoặc thông báo hệ thống).
- [x] List base dùng `GtkColumnView`: sắp xếp có mũi tên, checkbox, nút xóa và nút dừng trên từng hàng, bấm hàng để mở dialog xem, `AdwStatusPage` khi trống, cập nhật model tại chỗ (giữ selection và vị trí cuộn).
- [x] Dialog xác nhận dùng chung (`AdwAlertDialog`, động từ cụ thể, Esc để hủy, Enter không kích hoạt thao tác phá hủy) và khung action dialog (nút xác nhận chỉ bật khi đủ trường).
- [x] `ui/charts.py`: biểu đồ cơ cấu (thanh hoặc vòng) và biểu đồ đường theo thời gian, luôn kèm nhãn giá trị.
- [x] `connection/view.py`: dialog thêm (có tùy chọn kết nối ngay), sửa (thay bí mật mà không hiện giá trị cũ), xóa, xem (kèm `info`).
- [x] Test: logic lập lịch của poller (không cần GLib thật) và các hàm tính của biểu đồ.

Đã chạy thử trên Docker 29 thật (broadway, không mở cửa sổ trên desktop). Chưa kiểm: hộp thoại Polkit khi start/stop runtime mức hệ thống.

### Giai đoạn 5. Registry và Image

- [x] `registry/`: thêm, sửa, xóa registry gắn với connection. Thông tin đăng nhập lưu qua `SecretStore`. Log ghi tên và địa chỉ.
- [x] Image list: tên kèm tag và dung lượng.
- [x] Pull nền: phân tích reference, yêu cầu chọn registry khi reference không có host và connection có nhiều registry. Gửi thông báo khi xong hoặc lỗi.
- [x] Sửa tại chỗ: thêm tag, gỡ tag. Gỡ tag cuối cùng được xử lý như Xóa.
- [x] Sửa metadata: sinh Dockerfile `FROM <id>` kèm LABEL, ENV, CMD, ENTRYPOINT, USER, WORKDIR, EXPOSE, VOLUME, STOPSIGNAL, HEALTHCHECK, rồi build nền. Bắt buộc tag mới.
- [x] Xóa: chặn khi còn container dùng image, kể cả container đã dừng.
- [x] Dialog xem: ID, digest, arch, OS, variant, thời điểm tạo, dung lượng, layer, history, tag và label.
- [x] Sao chép image Source → Target: trực tiếp khi runtime hỗ trợ, hoặc qua Bridge (pull và push khi Bridge có runtime, save, tải về rồi load khi không có).
- [x] Test: phân tích reference, sinh Dockerfile, các quy tắc chặn xóa, chọn chiến lược sao chép.

Đã kiểm trên Docker 29 thật: pull, tag, rebuild đủ mọi trường metadata, chặn xóa khi có container, sao chép, gỡ tag, keyring. Hai điểm khác đặc tả: (1) Docker Engine API và libpod API không có cách gửi image thẳng giữa hai daemon, nên chỉ có phương thức đi qua máy đang chạy ứng dụng; (2) Bridge luôn dùng save rồi load, kể cả khi có runtime, vì không có giao thức pull từ một daemon.

### Giai đoạn 6. Container

- [x] List: tên, image, trạng thái. Có spread mode và compose mode (gom theo label `com.docker.compose.project`, cũng là label mà podman-compose dùng).
- [x] Tạo từ image hoặc nhân bản từ container khác. Phần chính gồm env, port, network, volume; phần ít dùng nằm trong vùng thu gọn.
- [x] Dừng và xóa một hay nhiều container, hoặc một hay nhiều compose project, đều có xác nhận.
- [x] Dialog xem: tab Overview, tab Statistics (poll 1 giây khi tab đang mở, CPU, RAM, network IO, disk IO, có giá trị chữ), tab Terminal (VTE với exec của SDK).
- [x] Test: gom compose, dựng cấu hình tạo container, nhân bản, tính CPU% và các chỉ số IO.

Đã kiểm trên Docker thật: tạo với đủ tùy chọn, nhân bản, thống kê, exec terminal (gõ lệnh, đổi kích thước, đóng), dừng, xóa. Chưa kiểm widget VTE vì máy dev chưa có `gir1.2-vte-3.91`, và chưa kiểm với Podman thật.

### Giai đoạn 7. Volume

- [x] List: tên, driver. Tạo volume với tên (có thể trống) và driver; vùng thu gọn gồm label và tùy chọn driver.
- [x] Dialog xem: dữ liệu usage tải lúc mở, danh sách container đang tham chiếu.
- [x] Xóa có chặn khi đang dùng. Prune có dialog nói rõ đây là xóa hàng loạt.
- [x] Export: Podman dùng `volume export`, Docker dùng container tạm và đọc luồng tar.
- [x] Import: trộn vào volume đã có (dialog nói rõ hành vi), Podman dùng `volume import`, Docker dùng container tạm.
- [x] Sao chép qua Bridge, cho phép Source và Target là hai runtime khác nhau, tạo volume rỗng trên Target khi chưa có.
- [x] Test: điều kiện "đang dùng", chọn chiến lược export và import, luồng sao chép (dùng `FakeRuntime`).

Đã kiểm trên Docker thật: tạo, import, export (tar giữ quyền và chủ sở hữu), sao chép, chặn xóa khi có container tham chiếu. Container tạm dùng một image rỗng tạo tại chỗ, nên không cần pull gì. Chưa chạy prune trên daemon thật (sẽ xóa dữ liệu của máy dev), chưa kiểm với Podman thật.

### Giai đoạn 8. Network

- [x] List: tên, driver. Danh sách driver lấy từ runtime.
- [x] Tạo: phần chính gồm tên, driver, subnet, gateway; vùng thu gọn gồm dải IP, internal, IPv6, label, IPAM driver, MTU, interface cha và mode cho macvlan/ipvlan, attachable cho overlay. Ràng buộc macvlan/ipvlan chỉ cho Podman rootful.
- [x] Sửa DNS: chỉ Podman với backend netavark. Thao tác bị ẩn trên Docker.
- [x] Dialog xem, gắn container (IP và alias), gỡ container.
- [x] Xóa có chặn mạng có sẵn và mạng còn container gắn vào. Prune.
- [x] Test: validate CIDR và gateway, nhận diện mạng có sẵn, ma trận driver theo runtime và mode.

Đã kiểm trên Docker thật: tạo bridge và macvlan, gắn container với IP và alias, gỡ, chặn xóa. Docker cho phép xóa network còn container đã dừng gắn vào, nên ứng dụng tự kiểm tra cả container dừng, cho cả xóa lẫn prune. Chức năng Podman (sửa DNS, tạo network) mới đối chiếu với mã nguồn Podman 5.4, chưa chạy thật.

### Giai đoạn 9. System

- [x] Phần dung lượng: biểu đồ cơ cấu theo các nhóm có trong `system df`, phần đang dùng so với phần thu hồi được, bảng số, nút làm mới. Biểu đồ đĩa chỉ hiện khi `info` trả số.
- [x] Phần sự kiện: stream `system events` chạy ở worker thread, lọc theo loại resource, mỗi dòng gồm thời điểm, loại, hành động và tên.
- [x] Prune theo nhóm (volume tắt sẵn, build cache chỉ khi runtime có), chạy nền, tải lại dung lượng khi xong.
- [x] Test: chuẩn hóa `system df` của Docker và Podman, lọc sự kiện, dựng tham số prune.

Đã kiểm trên Docker thật: số liệu dung lượng và stream sự kiện. **Prune chưa chạy trên daemon thật** vì sẽ xóa dữ liệu của máy dev; mới có test với runtime giả.

### Giai đoạn 10. App shell và Settings

- [x] `shell.py`: StatusNotifierItem với id `docker-ui`, category ApplicationStatus, status Active. Menu dbusmenu gồm ba mục: dòng trạng thái, Mở cửa sổ chính, Thoát. Activate mở cửa sổ.
- [x] Vòng đời: đóng cửa sổ thì ẩn hoặc thoát theo setting. Thoát gỡ item, dừng poll và tác vụ nền.
- [x] Settings: `AdwPreferencesDialog` một trang, ba mục, áp dụng ngay, mở từ menu header bar.
- [x] Autostart: ghi hoặc xóa `~/.config/autostart/docker-ui.desktop` trỏ tới `sys.executable`.
- [x] Test: sinh nội dung file autostart, dựng cây menu dbusmenu (dạng dữ liệu thuần).

Đã kiểm trên GNOME thật (Ubuntu 26.04, Wayland): icon đăng ký với `org.kde.StatusNotifierWatcher`, extension AppIndicator không báo lỗi trong journal; `GetLayout`, `Event`, `Activate` và `Quit` chạy đúng qua D-Bus; đóng cửa sổ thì ẩn khi có tray và setting bật, thoát khi tắt setting hoặc không có tray; file autostart qua được `desktop-file-validate` (ghi vào thư mục cấu hình tạm). Chưa kiểm bằng mắt: hình icon trên top bar, bấm chuột thật vào menu, và đăng nhập lại để autostart chạy.

### Giai đoạn 11. Đóng gói và release

- [x] File spec PyInstaller onefile: gom typelib GI (Gtk 4, Adw 1, Vte 3.91, Secret 1), icon, hook cần thiết.
- [x] `.github/workflows/release.yml`: kiểm tag bằng regex `^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$`, kiểm tag nằm trên `main` bằng `git merge-base --is-ancestor`, build trên `ubuntu-24.04` (`docker-ui-linux-amd64`) và `ubuntu-24.04-arm` (`docker-ui-linux-arm64`), tạo Release đúng tên tag với ghi chú sinh từ commit.
- [x] Script kiểm tag kèm unit test.
- [ ] Chạy thử file thực thi trên một máy GNOME sạch.

Đã kiểm (amd64): build trong container Ubuntu 24.04 ra một file 50 MB; file đó chạy trên Ubuntu 26.04 (Wayland thật, renderer phần cứng): kết nối Docker, đăng ký icon top bar, thoát sạch, dùng GTK và libadwaita đóng gói kèm. GTK 4.14 đóng gói in cảnh báo "Theme parser error" khi đọc theme Yaru mới hơn của máy đích. Chưa kiểm: `release.yml` (chỉ chạy khi push tag), bản arm64, máy GNOME sạch, và thao tác tay trên giao diện của bản đóng gói (gồm terminal).

### Giai đoạn 12. Hoàn thiện và v0.1.0

- [x] Rà theo GNOME HIG: tooltip và nhãn accessibility cho nút chỉ có icon, thao tác chính dùng được bằng bàn phím, dialog modal.
- [x] Soát log để chắc không lộ bí mật.
- [x] README: yêu cầu hệ thống, cách chạy từ source, cách build.
- [ ] Smoke test trên Docker rootful (đã), Podman rootless (đã), Docker rootless, Podman rootful và một daemon từ xa.
- [ ] Gắn annotated tag `v0.1.0` trên `main`.

Đã làm: phím tắt chuyển tab, tạo mới, cài đặt và thoát; Enter gửi form; checkbox đọc được tên record; gỡ một tag (không phải tag cuối) dùng toast có nút Undo thay cho hộp thoại, đã thử trên Docker thật bằng một tag tạm; lỗi tác vụ nền chỉ ghi loại lỗi vào log vì nội dung lỗi build có thể chứa biến môi trường. "Ngắt container" vẫn hỏi bằng hộp thoại vì Undo không khôi phục được IP và alias cũ. Chưa làm: kiểm bằng trình đọc màn hình (Orca). Smoke test mới có Docker rootful; chưa có Docker rootless, Podman và daemon từ xa. Tag `v0.1.0` chờ chủ repo quyết định vì sẽ công khai bản phát hành.

Đã kiểm trên Podman 5.7 rootless thật: bật và tắt runtime qua D-Bus, pull, tag, rebuild, save/load, tạo và nhân bản container, thống kê, terminal (cả widget VTE), volume (export, import, sao chép hai chiều với Docker), network (sửa DNS, connect, disconnect), `system df`, sự kiện, prune. Đợt này phát hiện và đã sửa: sao chép image làm tag trùng tên ở máy đích bị chuyển sang image khác; nhân bản container trên Podman sai network; Disconnect bị tự kết nối lại; app báo lỗi lúc mở với runtime chưa chạy; hộp thoại Stop Podman nói sai rằng container sẽ dừng.

## Rủi ro cần làm spike sớm

| Rủi ro | Cách xử lý |
|---|---|
| Endpoint export/import volume của libpod chỉ có từ Podman 5.6 (Ubuntu 24.04 đóng gói 4.9). Ứng dụng báo lỗi rõ ràng trên bản cũ. podman-py còn giữ cả file tar trong RAM. | Giai đoạn 7 dùng `client.api` với `stream=True`. |
| podman-py không có network update. | Giai đoạn 8 gọi `POST /networks/{name}/update` qua `client.api`; cần đối chiếu body với tài liệu libpod. |
| podman-py bỏ qua cấu hình TLS. | `factory.connect` từ chối Podman kèm TLS (`UnsupportedError`). Dùng `ssh://`. |
| SSH của podman-py tắt kiểm tra host key; docker-py cần paramiko và không nhận identity. | Đã thay bằng `runtime/ssh_tunnel.py` dùng `ssh` của hệ thống. Máy phải tin host key từ trước, và khóa có passphrase phải nằm trong ssh-agent. |
| Bundle GTK 4, libadwaita và VTE vào PyInstaller onefile có thể lỗi khi máy đích khác phiên bản. | Thử build sớm, có thể ngay sau giai đoạn 4. Cân nhắc chỉ gom typelib và dùng thư viện hệ thống. |
| Docker không có API sao chép image trực tiếp giữa hai daemon; Podman có `image scp`. | Chỉ hiện phương thức "trực tiếp" khi cặp runtime hỗ trợ. Các trường hợp khác đi qua Bridge. |
| `PyGObject` cài từ PyPI cần `libgirepository-2.0-dev` và `libcairo2-dev` trên máy dev. | Ghi vào README. CI không cài group `gui`. |
| Extension AppIndicator có thể không bật. | Kiểm tra `org.kde.StatusNotifierWatcher` có tồn tại không. Nếu không, ghi log và bỏ qua icon, đồng thời buộc đóng cửa sổ là thoát. |

## Môi trường dev cần chuẩn bị

- Cài `uv` (https://docs.astral.sh/uv/).
- Cài các gói hệ thống cho GTK 4, libadwaita, VTE GTK 4, libsecret và gobject-introspection. Trên Ubuntu 24.04: `libgtk-4-dev libadwaita-1-dev gir1.2-adw-1 gir1.2-vte-3.91 gir1.2-secret-1 libgirepository-2.0-dev libcairo2-dev`.
- Cài Docker hoặc Podman để smoke test.
