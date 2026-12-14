# Tài liệu yêu cầu thiết kế ứng dụng Docker UI cho Linux trên nền GNOME

## Yêu cầu hệ thống

- Runtime: Docker hoặc Podman đã được cài trên máy.
- Hệ điều hành: Linux, kiến trúc amd64 hoặc arm64.
- Môi trường desktop: GNOME với GTK 4 trở lên.
- GNOME Shell extension AppIndicator and KStatusNotifierItem Support (`appindicatorsupport@rgcjonas.gmail.com`) đã được cài và đang bật. Extension này vẽ icon StatusNotifierItem lên top bar.
- Python: phiên bản 3.13 trở lên đã được cài trên hệ thống.

## Yêu cầu công nghệ

- Viết ứng dụng bằng Python 3.13 trở lên.
- Dùng uv để quản lý phiên bản Python, virtual environment và package.
- Gọi Docker và Podman, cả rootless lẫn daemon, qua Docker SDK (https://docker-py.readthedocs.io/en/stable/index.html) và Podman SDK (https://github.com/containers/podman-py).
- Dựng giao diện native cho GNOME bằng GTK 4 và Libadwaita.
- Đóng gói bằng PyInstaller thành một file thực thi duy nhất trên Linux. Bản phát hành cho cộng đồng chỉ gồm file này và không yêu cầu bước cài đặt.

## Quy tắc coding

- Viết source code bằng tiếng Anh.
- Tuân thủ PEP 8. Lint bằng pylint và ruff. Kiểm tra kiểu bằng mypy. Annotation phải đầy đủ, hạn chế kiểu `Any`, và mọi hàm có docstring. Khi docstring dẫn nguồn bên ngoài, ghi kèm link.
- Ưu tiên thư viện chuẩn của Python và hạn chế thư viện bên thứ ba.
- Áp dụng design pattern hướng đối tượng một cách chặt chẽ. Đảm bảo code dễ bảo trì, linh hoạt và tái sử dụng được.
- Ưu tiên cách làm đơn giản. Chỉ tăng độ phức tạp khi yêu cầu thực sự đòi hỏi. Mỗi module có một phạm vi rõ và tách biệt với module khác.
- Bố cục source code theo cấu trúc chuẩn của một dự án Python.
- Ưu tiên sinh nội dung file bằng công cụ thay vì viết tay, để giảm sai sót khi phát triển.
- Bật pre-commit với các hook phổ biến của dự án.
- Viết unit test bằng package `unittest` của thư viện chuẩn. Bao phủ các case chính của từng module.
- Đặt tên biến, method, function và file theo `snake_case`. Hằng số viết chữ hoa. Tên class dùng PascalCase.
- Dùng cú pháp Python hiện đại.

## Tính năng

### 1. Tổng quan

Ứng dụng là một Docker UI trên Linux, quản lý được cả Docker và Podman ở hai chế độ rootless và daemon. Dự án tồn tại vì hiện chưa có ứng dụng desktop nào làm việc này trên Linux.

Tên ứng dụng: Docker UI

Mã ứng dụng: docker-ui

### 2. Một số tính năng chung

1. Thông báo

Ứng dụng dùng hệ thống thông báo sẵn có của GNOME. Các thao tác chạy ngầm, như pull image, sao chép và dọn dữ liệu, báo kết quả qua kênh này khi hoàn tất hoặc khi thất bại.

2. Cơ chế ask and grant permission

Khi một thao tác cần quyền mà phiên làm việc hiện tại chưa có, ứng dụng xin quyền qua Polkit. Đây là cơ chế ủy quyền mặc định của GNOME: GNOME Shell hiện hộp thoại để người dùng cấp hoặc từ chối quyền. Ứng dụng không tự dựng dialog mật khẩu và không lưu mật khẩu.

Người dùng cấp quyền thì thao tác tiếp tục. Người dùng từ chối hoặc đóng hộp thoại thì thao tác dừng, và ứng dụng báo rằng quyền chưa được cấp. Những lần sau tuân theo chính sách Polkit đã ghi nhận, nên ứng dụng không hỏi lại khi chính sách đã cho phép.

Cơ chế này áp dụng khi khởi động hoặc dừng runtime ở mức hệ thống, và khi một thao tác của runtime đòi hỏi quyền quản trị.

Tham chiếu: https://developer.gnome.org/documentation/introduction/overview/services.html

3. Biểu đồ

Số liệu cần nhìn cơ cấu hoặc diễn biến thì hiển thị bằng biểu đồ, và vẫn kèm giá trị chữ để đọc được con số chính xác. Quy tắc này áp dụng cho dung lượng đĩa, dung lượng lưu trữ, thống kê container và các số liệu tổng hợp của System module.

### 3. Connection module

Ứng dụng tự phát hiện các runtime dùng được trên máy. Người dùng có thể khởi động runtime từ ứng dụng. Khi runtime sẵn sàng, ứng dụng tự kết nối nếu profile bật tự kết nối.

Kết nối đi qua Unix domain socket, TCP socket, hoặc URI SSH khi runtime hỗ trợ. Người dùng cũng có thể nhập endpoint thủ công.

Ứng dụng quản lý nhiều profile cùng lúc. Ví dụ máy có cả Podman và Docker thì ứng dụng tự thêm hai profile, và người dùng quản lý đồng thời hai kết nối. Nếu người dùng thêm một Docker daemon ở máy khác, profile thứ ba xuất hiện trong cùng danh sách. Người dùng chuyển profile để quản lý tài nguyên của từng kết nối.

Nhóm tính năng này gọi là Connection.

Người dùng thêm, sửa, xóa và bật hoặc tắt từng connection.

Data model của connection:

- id: định danh ổn định do ứng dụng sinh. Giá trị này không đổi khi người dùng sửa profile.
- name: tên dễ đọc do người dùng đặt. Trường này tùy chọn. Khi bỏ trống, ứng dụng đặt tên từ runtime và endpoint.
- description: mô tả do người dùng nhập. Trường này tùy chọn.
- runtime: `docker` hoặc `podman`.
- mode: `rootless` hoặc `rootful`. Docker rootless là dockerd chạy theo người dùng; daemon hệ thống là `rootful`.
- endpoint: `unix://...`, `tcp://host:port`, hoặc `ssh://user@host/...` khi runtime hỗ trợ SSH.
- tls: bật hoặc tắt. Khi bật, profile lưu CA, chứng chỉ client, khóa client và cờ bỏ qua kiểm tra chứng chỉ. TLS chỉ dùng cho endpoint TCP. Dialog xem không hiển thị nội dung khóa riêng.
- identity: đường dẫn khóa cho endpoint SSH. Trường này tùy chọn.
- autostart: cho phép ứng dụng khởi động runtime hay không.
- autoconnect: tự kết nối khi runtime sẵn sàng hay không.
- enabled: profile đang bật hay tắt.

Mật khẩu, token, khóa TLS và khóa SSH không ghi vào log. Dialog xem không hiện lại giá trị bí mật; dialog sửa cho phép thay giá trị mới mà không cần hiển thị giá trị cũ.

Các thao tác:

1. Thêm

Thêm connection bằng dialog. Dialog có tùy chọn kết nối ngay sau khi tạo.

2. Sửa

Sửa thông tin connection bằng dialog.

3. Xóa

Xóa connection sau khi người dùng xác nhận trong dialog.

4. Xem

Mở dialog thông tin connection. Dialog gồm các trường của profile và, khi đã kết nối, thông tin runtime lấy từ API `info`: phiên bản server, hệ điều hành, kiến trúc và cờ rootless.

Trong một connection, người dùng quản lý các resource sau:

- registry
- image
- container
- volume
- network
- system

Chi tiết từng resource nằm ở các mục tiếp theo.

### 4. Image registry

Ứng dụng quản lý registry trên từng connection, gồm cả private registry cần xác thực. Thông tin đăng nhập gắn với connection, vì Docker và Podman rootless dùng các kho xác thực khác nhau.

Các thao tác:

1. Thêm

Thêm registry bằng dialog. Dialog gồm tên hiển thị, địa chỉ registry và, với registry cần xác thực, tên đăng nhập cùng mật khẩu hoặc token.

2. Sửa

Sửa registry đã có bằng dialog. Người dùng có thể đổi thông tin đăng nhập mà không cần ứng dụng hiển thị lại mật khẩu hoặc token hiện tại.

3. Xóa

Xóa registry đã có sau khi người dùng xác nhận trong dialog.

### 5. Image module

Image là một tài nguyên chính của container runtime. Module này quản lý image trên từng connection.

Các thao tác cần hỗ trợ:

1. Pull image

Người dùng pull image từ một registry đã cấu hình trên connection đó.

Nếu reference không ghi host registry và connection có nhiều hơn một registry, dialog yêu cầu chọn registry dùng để pull. Nếu reference đã có host, ứng dụng dùng đúng registry đó.

Pull chạy ngầm và không chặn luồng giao diện. Khi pull xong hoặc thất bại, ứng dụng gửi thông báo hệ thống.

2. Sao chép

Connection đang giữ image gọi là Source. Connection nhận image gọi là Target. Máy đang chạy ứng dụng gọi là Bridge.

Người dùng sao chép image từ Source sang Target. Dialog của thao tác này cho phép chọn phương thức và đặt tên image trên Target. Có hai phương thức:

- Sao chép trực tiếp từ Source sang Target bằng giao thức sẵn có của runtime.
- Sao chép gián tiếp qua Bridge.
    - Nếu Bridge có cài Docker hoặc Podman, ứng dụng pull image từ Source về Bridge, rồi push lên Target.
    - Nếu Bridge không có runtime, ứng dụng dump image trên Source, tải bản dump về Bridge, rồi upload và load lên Target.

Thao tác chạy ngầm. Khi xong hoặc thất bại, ứng dụng gửi thông báo hệ thống.

3. Sửa

Người dùng sửa image trong dialog. Docker Engine và Podman chỉ cho đổi tag trên cùng image ID. Metadata trong image config không có API cập nhật tại chỗ; muốn đổi metadata thì ứng dụng tạo image mới và giữ nguyên các layer.

Sửa được tại chỗ:

- Thêm tag dạng `repository:tag` trỏ tới cùng image ID. Thao tác này không sao chép layer.
- Gỡ một tag. Nếu image còn tag khác, image vẫn còn. Nếu đó là tag cuối cùng, ứng dụng xử lý như thao tác Xóa và áp dụng cùng điều kiện chặn khi có container đang dùng image.

Không sửa tại chỗ. Các trường dưới đây nằm trong image config. Ứng dụng đổi chúng bằng một bản build mới lấy image hiện tại làm `FROM`, chỉ thêm các chỉ thị metadata tương ứng, để runtime tái sử dụng layer. Dialog bắt buộc một tag mới cho image kết quả. Image gốc giữ nguyên cho đến khi người dùng xóa.

- label
- biến môi trường (`Env`)
- `Cmd`
- `Entrypoint`
- `User`
- `WorkingDir`
- `ExposedPorts`
- khai báo `Volume`
- `StopSignal`
- `Healthcheck`

Chỉ xem, không sửa:

- image ID và digest
- architecture, OS và variant
- thời điểm tạo
- dung lượng
- danh sách layer và history

Tham chiếu: Docker Engine API có `POST /images/{name}/tag` và không có endpoint cập nhật image config (https://docs.docker.com/reference/api/engine/version/v1.57/). Podman dùng cùng mô hình với `podman tag` và `podman build` (https://docs.podman.io/en/latest/markdown/podman-build.1.html).

4. Xóa

Người dùng xóa image trên connection từ ứng dụng. Ứng dụng từ chối xóa image đang được một container sử dụng, kể cả container đã dừng.

5. Xem

Người dùng xem thông tin chi tiết của image trong dialog. Dialog gồm các trường chỉ xem ở thao tác Sửa, cùng tag, label và metadata hiện tại.

### 6. Container module

Container module quản lý container trên connection, gồm container đang chạy và container đã dừng.

Danh sách container có hai chế độ hiển thị:

- spread mode: danh sách phẳng các container.
- compose mode: danh sách hai cấp, gom các container thuộc cùng một compose project.

Các thao tác cần hỗ trợ:

1. Tạo

Người dùng tạo container từ một image, hoặc nhân bản từ một container khác.

Dialog tạo gồm các cấu hình phổ biến ở phần chính, ví dụ biến môi trường, ánh xạ cổng, network và volume. Các cấu hình ít dùng nằm trong vùng thu gọn, để phần chính của dialog dễ đọc.

2. Dừng

Người dùng dừng một hoặc nhiều container, hoặc một hoặc nhiều compose project khi danh sách đang ở compose mode. Thao tác cần dialog xác nhận.

3. Xóa

Người dùng xóa một hoặc nhiều container, hoặc một hoặc nhiều compose project khi danh sách đang ở compose mode. Thao tác cần dialog xác nhận.

4. Xem

Người dùng xem chi tiết container trong dialog. Dialog chia thành các tab:

- Overview: metadata của container.
- Statistics: biểu đồ theo thời gian cho CPU, RAM, network IO và disk IO của container. Biểu đồ cập nhật trực tiếp khi dialog còn mở, và mỗi chuỗi có kèm giá trị chữ.
- Terminal: shell tương tác với container.

### 7. Volume module

Volume là lưu trữ bền, tách khỏi vòng đời của container. Docker và Podman đều có volume qua SDK. Driver mặc định là `local`. Tùy chọn của driver là các cặp khóa-giá trị; với driver `local`, các khóa thường gặp là `type`, `device` và `o`.

Tên, driver và tùy chọn driver không đổi sau khi tạo trên volume local của Docker và trên Podman. Docker chỉ có API cập nhật volume cho cluster volume của Swarm, và API đó chỉ đổi availability. Vì vậy module không có dialog sửa volume. Muốn đổi driver hoặc tùy chọn, người dùng tạo volume mới.

Một volume được coi là đang dùng khi còn container tham chiếu tới nó, kể cả container đã dừng.

Các thao tác:

1. Tạo

Tạo volume bằng dialog. Phần chính gồm tên và driver. Tên có thể bỏ trống để runtime tự đặt. Vùng thu gọn gồm label và tùy chọn driver.

2. Xem

Dialog hiển thị tên, driver, mount point, thời điểm tạo, scope, label, tùy chọn driver, và các container đang tham chiếu volume. Dung lượng và số tham chiếu lấy từ dữ liệu usage của runtime; ứng dụng tải phần này khi người dùng mở dialog vì lượt đọc có thể chậm.

3. Xóa

Xóa một volume sau khi người dùng xác nhận. Ứng dụng từ chối xóa volume đang được container sử dụng.

4. Dọn volume không dùng

Xóa mọi volume không còn container tham chiếu. Dialog xác nhận nêu rõ đây là xóa hàng loạt, không phải xóa một volume. Thao tác chạy ngầm và báo kết quả bằng thông báo hệ thống.

5. Xuất

Xuất nội dung volume thành một file tar do người dùng chọn. Trên Podman, ứng dụng dùng `volume export`. Trên Docker, engine không có API xuất volume; ứng dụng chạy một container tạm, mount volume và đọc luồng tar từ container đó. Thao tác chạy ngầm.

Tham chiếu: https://docs.podman.io/en/latest/markdown/podman-volume-export.1.html

6. Nhập

Nhập một file tar vào một volume đã tồn tại. Import không tạo volume mới và không xóa dữ liệu cũ trước: nội dung tar được trộn vào volume, file trùng đường dẫn bị ghi đè. Dialog nói rõ hành vi này. Trên Podman, ứng dụng dùng `volume import`. Trên Docker, ứng dụng dùng container tạm để giải nén tar vào mount point. Thao tác chạy ngầm.

Tham chiếu: https://docs.podman.io/en/latest/markdown/podman-volume-import.1.html

7. Sao chép

Sao chép volume từ Source sang Target qua Bridge, với cùng cách gọi Source, Target và Bridge như mục Image. Source và Target được phép là hai runtime khác nhau.

Dialog cho phép đặt tên volume trên Target. Nếu Target chưa có volume đó, ứng dụng tạo volume rỗng trước khi nhập dữ liệu. Phần dữ liệu đi theo đường xuất rồi nhập: tar rời Source, qua Bridge, rồi vào volume trên Target. Thao tác chạy ngầm và báo kết quả bằng thông báo hệ thống.

### 8. Network module

Network là mạng do người dùng định nghĩa để gắn container vào. Danh sách driver lấy từ runtime, không ghi cứng trong mã nguồn. Các driver dựng sẵn cần hỗ trợ trong dialog:

- Docker: `bridge`, `macvlan`, `ipvlan`, và `overlay` khi Swarm đang bật. `host` và `none` là mạng có sẵn, không tạo bằng thao tác này.
- Podman: `bridge`, `macvlan` và `ipvlan`. `macvlan` và `ipvlan` cần Podman rootful vì mạng rootless không gắn được vào interface của host. Hai driver này không hỗ trợ publish cổng.

Mạng có sẵn không xóa và không sửa. Với Docker đó là `bridge`, `host` và `none`. Với Podman đó là mạng mặc định `podman`.

Các thao tác:

1. Tạo

Tạo network bằng dialog. Phần chính gồm tên, driver, subnet theo CIDR và gateway. Vùng thu gọn gồm dải IP cấp cho container, cờ internal, IPv6, label, IPAM driver và tùy chọn driver. Tùy chọn dùng chung gồm MTU. Với `macvlan` và `ipvlan`, tùy chọn gồm interface cha trên host và mode: `bridge`, `private`, `vepa`, `passthru` cho macvlan; `l2`, `l3`, `l3s` cho ipvlan. Với overlay của Docker, vùng thu gọn thêm cờ attachable.

Tham chiếu: https://docs.podman.io/en/latest/markdown/podman-network-create.1.html

2. Sửa

Docker không có API sửa cấu hình network sau khi tạo. Trên Docker, ứng dụng không hiện thao tác này.

Podman chỉ cho đổi DNS server của network đã có, qua `podman network update`, và chỉ khi backend là netavark. Dialog thêm hoặc bớt địa chỉ DNS. Driver, subnet và gateway giữ nguyên.

Tham chiếu: https://docs.podman.io/en/latest/markdown/podman-network-update.1.html

3. Xem

Dialog hiển thị tên, ID, driver, scope, thời điểm tạo, subnet, gateway, dải IP, tùy chọn, label, cờ internal và danh sách container đang gắn vào network.

4. Kết nối container

Dialog chọn một container trên cùng connection để gắn vào network. Người dùng có thể nhập IP và network alias khi runtime cho phép.

5. Ngắt container

Dialog chọn một container đang gắn vào network để gỡ ra.

6. Xóa

Xóa network sau khi người dùng xác nhận. Ứng dụng từ chối xóa mạng có sẵn và mạng còn container gắn vào, kể cả container đã dừng.

7. Dọn network không dùng

Xóa các network do người dùng tạo mà không còn container nào gắn vào. Mạng có sẵn không nằm trong tập này. Dialog xác nhận nêu rõ đây là xóa hàng loạt. Thao tác chạy ngầm và báo kết quả bằng thông báo hệ thống.

### 9. System module

System module cho biết connection đang dùng bao nhiêu dung lượng và runtime vừa xảy ra việc gì. Docker và Podman đều cung cấp các số liệu này qua `system df`, `system events` và `system prune`.

Dung lượng lưu trữ lấy từ `system df`, theo từng nhóm runtime trả về: image, container và volume. Docker có thêm nhóm build cache; Podman không có nhóm này trong `system df`, nên ứng dụng chỉ vẽ nhóm nào có trong kết quả. Với mỗi nhóm, số liệu gồm tổng số đối tượng, số đang dùng, dung lượng và phần có thể thu hồi. Phần có thể thu hồi của image là ước lượng: image dùng chung layer có thể làm con số này lớn hơn dung lượng một lần dọn thực sự giải phóng.

Dung lượng đĩa là sức chứa của nơi runtime lưu dữ liệu, gồm phần đã dùng và phần còn trống. Ứng dụng chỉ vẽ biểu đồ này khi API `info` của runtime trả về các số đó. Ứng dụng không lấy dung lượng đĩa của máy đang chạy giao diện để thay cho daemon ở xa.

Tham chiếu: https://docs.docker.com/reference/cli/docker/system/df/ và https://docs.podman.io/en/latest/markdown/podman-system-df.1.html

Các thao tác:

1. Xem

Màn hình của module gồm hai phần.

Phần dung lượng dùng biểu đồ. Dung lượng lưu trữ là biểu đồ cơ cấu theo image, container, volume và build cache khi có, cùng phần đang dùng so với phần có thể thu hồi. Dung lượng đĩa, khi runtime trả về, là biểu đồ phần đã dùng trên sức chứa của thư mục lưu trữ. Bên cạnh biểu đồ là bảng số: tổng, đang dùng, dung lượng và phần có thể thu hồi. Đọc dung lượng có thể chậm, nên màn hình tải số liệu khi mở và có thao tác làm mới.

Phần sự kiện là dòng sự kiện trực tiếp từ `system events`. Mỗi dòng gồm thời điểm, loại, hành động và tên đối tượng. Người dùng lọc theo loại resource. Phần này là danh sách, không phải biểu đồ.

2. Dọn

Dọn dữ liệu không dùng trên connection sau khi người dùng xác nhận. Dialog cho phép chọn từng nhóm: container đã dừng, image không dùng, network không dùng, volume không dùng và build cache khi runtime có nhóm này. Volume không dùng tắt sẵn, vì volume giữ dữ liệu người dùng. Thao tác chạy ngầm và báo kết quả bằng thông báo hệ thống. Sau khi xong, màn hình dung lượng tải lại.

### 10. App shell

Ứng dụng đặt một icon trên top bar suốt thời gian tiến trình chạy. Icon do extension AppIndicator and KStatusNotifierItem Support vẽ. Ứng dụng đăng ký item qua D-Bus, bằng Gio, theo hai giao thức mà extension này đọc được: `org.kde.StatusNotifierItem` và menu `com.canonical.dbusmenu`.

Ứng dụng không dùng `AyatanaAppIndicator3`, vì thư viện đó gắn với GTK 3 và không chạy cùng tiến trình GTK 4. Ứng dụng cũng không dùng `libayatana-appindicator-glib`, vì bản đó xuất menu `org.gtk.Menus` và extension không hiện menu đó.

Id của item là `docker-ui`. Category là ApplicationStatus. Status là Active khi tiến trình đang chạy. Icon là icon của ứng dụng.

Bấm icon mở menu. Nhấp đúp kích hoạt cửa sổ chính, đúng hành vi Activate của extension. Menu chỉ có ba mục:

- Một dòng trạng thái, không bấm được: tên connection đang focus nếu đã kết nối, hoặc trạng thái chưa kết nối.
- Mở cửa sổ chính.
- Thoát. Thoát gỡ item khỏi top bar, dừng poll và các thao tác chạy ngầm, rồi kết thúc tiến trình.

Khi cài đặt cho phép chạy tiếp sau khi đóng cửa sổ, icon ở lại trên top bar. Khi cài đặt đó tắt, đóng cửa sổ là thoát và icon biến mất.

Tham chiếu: https://github.com/ubuntu/gnome-shell-extension-appindicator và https://extensions.gnome.org/extension/615/appindicator-support/

### 11. Settings module

Settings là cài đặt của ứng dụng, không phải của từng connection. Người dùng mở từ menu trên header bar. Dialog là `AdwPreferencesDialog` với một trang. Thay đổi áp dụng ngay và được giữ cho lần chạy sau. Dialog không có nút Apply.

Chỉ có ba mục:

1. Tiếp tục chạy khi đóng cửa sổ

Mặc định bật. Khi bật, đóng cửa sổ để lại app shell trên top bar, và pull, sao chép cùng các thao tác chạy ngầm vẫn tiếp tục. Khi tắt, đóng cửa sổ là thoát ứng dụng.

2. Khởi động cùng phiên đăng nhập

Mặc định tắt. Khi bật, ứng dụng ghi một mục autostart của người dùng, trỏ tới file thực thi. Khi tắt, ứng dụng xóa mục đó. Phiên đăng nhập sau sẽ mở ứng dụng và icon trên top bar.

3. Thông báo hệ thống

Mặc định bật. Khi tắt, ứng dụng không gửi thông báo GNOME của các thao tác chạy ngầm. Toast trong cửa sổ vẫn hiện khi người dùng đang ở trong ứng dụng.

Settings không chứa những thứ tài liệu đã cố định: theme theo hệ thống, chu kỳ poll, và danh sách connection. Connection vẫn quản lý ở sidebar.

### 12. Log

Ứng dụng ghi log bằng package `logging` của thư viện chuẩn. Log phục vụ việc lần lại thao tác và lỗi. Ứng dụng không có màn hình xem log.

File log nằm tại `$XDG_STATE_HOME/docker-ui/docker-ui.log`. Nếu `$XDG_STATE_HOME` không được đặt, để trống, hoặc không phải đường dẫn tuyệt đối, dùng `~/.local/state/docker-ui/docker-ui.log`. Ứng dụng tự tạo thư mục khi chưa có. File và thư mục chỉ người dùng hiện tại đọc và ghi được.

File đang ghi xoay khi đạt 5 MiB. Ứng dụng giữ 3 file cũ, tên `docker-ui.log.1` đến `docker-ui.log.3`. File cũ hơn bị xóa. Nếu không tạo được file log, ứng dụng vẫn chạy và báo lỗi một lần.

Mỗi dòng gồm thời điểm có múi giờ, mức log, tên module và nội dung. Mức ghi ra file là INFO trở lên. Nhịp poll thành công và số liệu thống kê không được ghi.

Những việc được ghi:

- Khởi động và thoát, kèm phiên bản ứng dụng.
- Connection: thêm, sửa, xóa, bật hoặc tắt, kết nối thành công hoặc thất bại, và chuyển connection. Dòng log có id, tên, runtime, mode và endpoint.
- Registry: thêm, sửa, xóa. Dòng log có tên và địa chỉ.
- Thao tác làm đổi resource: pull, sao chép và sửa image, tạo, dừng và xóa container, tạo, xóa, xuất, nhập và sao chép volume, tạo, sửa, xóa network, gắn và gỡ container khỏi network, và dọn dữ liệu. Dòng log có connection, loại resource, tên hoặc id, và kết quả.
- Thao tác chạy ngầm: lúc bắt đầu, lúc xong, và khi lỗi. Không ghi từng dòng tiến trình của pull hay của bản build.
- Lỗi poll, một lần cho mỗi chuỗi lỗi liên tiếp.
- App shell: đăng ký icon và thoát từ menu trên top bar.
- Settings: tên mục vừa đổi và giá trị mới.
- Kết quả xin quyền Polkit: được cấp hoặc bị từ chối, kèm thao tác xin quyền.
- Exception không bắt được, kèm traceback.

Không ghi mật khẩu, token, nội dung khóa TLS, khóa SSH, biến môi trường của container, và nội dung file người dùng đưa vào container. Quy tắc này giữ nguyên điều đã nêu ở Connection module.

Tham chiếu: https://specifications.freedesktop.org/basedir/latest/ và https://docs.python.org/3/library/logging.handlers.html

## Kỹ thuật nâng cao

### 1. Cơ chế polling để cập nhật state của view

View đang mở lấy state mới bằng polling. GTK không an toàn khi gọi từ nhiều thread: chỉ main thread, thread đang chạy main loop, được đụng vào widget. Lượt gọi SDK có thể chặn, nên nó chạy ở worker thread. Kết quả trở về main thread bằng `GLib.idle_add`, rồi main thread mới cập nhật view.

Nhịp poll gắn vào main context bằng `GLib.timeout_add_seconds`. Hàm này phù hợp với chu kỳ từ một giây trở lên vì GLib xếp các timeout cùng mốc, đỡ đánh thức CPU hơn `timeout_add` theo mili giây.

Quy tắc:

- Danh sách resource của view đang hiện, gồm container, image, volume, network và registry, poll mỗi 2 giây.
- Tab Statistics của container poll mỗi 1 giây khi tab đó đang mở, để biểu đồ có điểm mới.
- `system df` không nằm trong poll này. Màn hình System tải lúc mở và khi người dùng làm mới, vì lượt đọc dung lượng chậm.
- `system events` giữ là một stream, không đổi thành poll.
- Mỗi view chỉ có một lượt poll đang chạy. Nếu lượt trước chưa xong, nhịp sau bỏ qua, không xếp thêm request.
- Poll dừng khi cửa sổ không hiện hoặc view không còn là trang hiện tại, và chạy lại khi người dùng quay lại.
- Đổi connection thì hủy poll của connection cũ và poll connection mới.
- Main thread cập nhật model tại chỗ. Selection, vị trí cuộn và dialog đang mở được giữ.
- Khi poll lỗi, view giữ state thành công gần nhất và báo lỗi. Danh sách không bị xóa trắng.

Tham chiếu: https://docs.gtk.org/gtk4/section-threading.html, https://pygobject.gnome.org/guide/threading.html và https://docs.gtk.org/glib/func.timeout_add_seconds.html

### 2. Nguyên tắc thiết kế UI cho ứng dụng GNOME native

Giao diện tuân theo GNOME Human Interface Guidelines. Nền tảng mà HIG mô tả là GTK 4 và Libadwaita. Ứng dụng dùng `AdwApplication`, `AdwApplicationWindow` và stylesheet của Libadwaita, theo theme sáng hoặc tối của hệ thống, và không gắn theme riêng.

Tham chiếu: https://developer.gnome.org/hig/ và https://developer.gnome.org/hig/principles.html

Bốn nguyên tắc của HIG áp vào ứng dụng này:

- Thiết kế cho người dùng. Thao tác chính làm được bằng bàn phím. Nút chỉ có icon phải có tooltip và nhãn accessibility. Cấu hình ít dùng nằm trong vùng thu gọn, như dialog tạo container đã mô tả.
- Giữ mỗi màn hình đơn giản. Mỗi resource của connection đang chọn là một tab. Thao tác dùng thường xuyên nằm trên header bar. Thao tác ít dùng nằm trong menu.
- Giảm việc người dùng phải nhớ và phải bấm. Runtime phát hiện sẵn ở Connection module. Nhãn ngắn, đúng việc.
- Tôn trọng sự chú ý. Dialog chỉ mở sau một thao tác có chủ đích của người dùng, và luôn modal với cửa sổ cha. Hành động không hoàn tác được, như xóa image, xóa volume và dọn dữ liệu, giữ dialog xác nhận đã mô tả ở từng module. Hành động hoàn tác được thì dùng toast có nút hoàn tác, không hỏi thêm một dialog.

Cấu trúc cửa sổ:

- Header bar nằm trong `AdwToolbarView`. Thao tác chính đặt ở đầu, tiêu đề hoặc bộ chuyển view đặt ở giữa, menu đặt ở cuối. Header bar đổi control theo tab hiện tại và chừa vùng trống để kéo cửa sổ.
- Cửa sổ chia hai vùng. Bên trái là sidebar connection. Phần còn lại là các tab resource của connection đang được chọn.
- Sidebar connection là một cột dọc. Mỗi connection là một nút vuông khoảng 48×48, hiện hai chữ cái đầu của `name`. Khi `name` trống, lấy hai chữ cái đầu của tên ứng dụng tự đặt từ runtime và endpoint. Tooltip của nút là tên đầy đủ. Connection đang chọn được đánh dấu. Chọn một connection là chuyển connection: các tab bên phải tải resource của connection đó.
- Nút cuối cùng của sidebar luôn là nút thêm connection, cùng kích thước vuông khoảng 48×48. Bấm nút này mở dialog thêm connection đã mô tả ở Connection module.
- Cửa sổ có kích thước tối thiểu. Dưới breakpoint chiều ngang, sidebar connection xếp thành một trang và header bar có nút quay lại.
- Phần bên phải tổ chức bằng tab. Mỗi tab là một loại resource của connection đang focus: registry, image, container, volume, network và system.
- Tab resource, trừ system, là một list các record. List hiện ngay trên hàng những thông tin đủ để nhận ra record và thấy trạng thái. Phần còn lại nằm trong dialog chi tiết. Các cột cần có trên list:
    - registry: tên, địa chỉ
    - image: tên kèm tag, dung lượng
    - container: tên, image, trạng thái
    - volume: tên, driver
    - network: tên, driver
- List dùng `GtkColumnView`, sắp xếp được. Mũi tên trên header chỉ chiều sắp xếp: xuống là thứ tự tự nhiên, lên là thứ tự ngược. Chữ chính và chữ phụ khác nhau bằng cỡ và độ đậm. Tab container vẫn có spread mode và compose mode đã mô tả ở Container module.
- Mỗi record có một checkbox để chọn, và một nút xóa cho riêng record đó. Record thuộc resource có thao tác dừng, tức container, có thêm nút dừng cho riêng record đó. Checkbox dùng cho các thao tác trên nhiều record đã mô tả ở từng module. Nút xóa và nút dừng vẫn đi qua dialog xác nhận của thao tác tương ứng.
- Bấm vào hàng của record, ngoài checkbox và các nút của hàng, mở dialog xem chi tiết của record đó.
- Tab system không phải list record. Tab này giữ dạng các section theo nhóm đã mô tả ở System module: dung lượng và sự kiện. Section dung lượng dùng biểu đồ. Section sự kiện là danh sách sự kiện, không có checkbox, nút xóa hay nút dừng.
- View trống dùng `AdwStatusPage`: một heading nói rõ trạng thái trống, một dòng mô tả, và nút cho thao tác tạo phần tử đầu tiên.
- Dialog xác nhận dùng `AdwAlertDialog`. Nút hủy đứng trước nút xác nhận. Nút xác nhận ghi bằng động từ cụ thể, ví dụ Xóa hoặc Dừng, không ghi OK. Phím Esc kích hoạt hủy. Phím Enter không kích hoạt thao tác phá hủy.
- Dialog tạo và sửa là action dialog: có header bar, heading mô tả việc đang làm, nút hủy và nút mang động từ của việc đó. Nút xác nhận chỉ bật khi đủ trường bắt buộc.
- Toast, qua `AdwToastOverlay`, dùng cho kết quả xảy ra khi người dùng đang ở trong cửa sổ. Thông báo hệ thống ở mục tính năng chung dùng khi kết quả đến lúc cửa sổ không được focus, như pull, sao chép và dọn dữ liệu chạy ngầm. Một sự kiện chỉ đi một trong hai kênh.
- Biểu đồ dùng màu của theme Libadwaita, cùng quy tắc ở mục Biểu đồ.

Tham chiếu bổ sung: https://developer.gnome.org/hig/patterns/containers/header-bars.html, https://developer.gnome.org/hig/patterns/containers/list-column-views.html, https://developer.gnome.org/hig/patterns/feedback/dialogs.html, https://developer.gnome.org/hig/patterns/feedback/placeholders.html và https://developer.gnome.org/hig/patterns/feedback/toasts.html

## Development

### CI/CD

Hai workflow trong `.github/workflows`:

- `ci.yml` chạy khi có pull request vào `main` và khi push lên `main`, tức sau khi merge. Workflow cài Python 3.13 bằng uv, chạy `uv sync --frozen --group dev`, rồi ruff, pylint, mypy và `unittest`. Job này không đóng gói và không tạo release.
- `release.yml` chỉ chạy khi có git tag được push. Workflow kiểm tra tag, build file thực thi, rồi tạo GitHub Release.

CI không cần GTK. Test mặc định không mở cửa sổ.

Tham chiếu: https://docs.github.com/en/actions/using-workflows/workflow-syntax-for-github-actions và https://github.com/astral-sh/setup-uv

### Quy tắc release

Tag có dạng `vX.Y.Z`. `X`, `Y` và `Z` là số nguyên không âm. Số lớn hơn 0 không có chữ số 0 đứng đầu. Tag không có hậu tố và không có tiền tố khác `v`. Ví dụ hợp lệ: `v0.1.0`, `v1.4.2`. Ví dụ không hợp lệ: `v1.2`, `v1.2.3-rc1`, `v01.2.3`.

Ý nghĩa ba số:

- `X` tăng khi có thay đổi không tương thích.
- `Y` tăng khi có tính năng mới mà bản cũ vẫn dùng được. `Z` về 0.
- `Z` tăng khi sửa lỗi mà không thêm tính năng. 

Tag là annotated tag, trỏ tới một commit đang nằm trên `main`. Không đẩy tag từ nhánh khác. Tag đã có GitHub Release thì không xóa và không trỏ sang commit khác.

Merge vào `main` không tạo release. Chỉ push tag `vX.Y.Z` mới tạo release.

### Release khi được tag

`release.yml` làm ba việc:

1. Từ chối tag không khớp `vX.Y.Z`, và từ chối tag không nằm trên `main`.
2. Build bằng PyInstaller thành một file thực thi, trên hai runner: `ubuntu-24.04` cho `linux-amd64` và `ubuntu-24.04-arm` cho `linux-arm64`. Runner cài GTK 4 và Libadwaita trước khi build. Tên file là `docker-ui-linux-amd64` và `docker-ui-linux-arm64`.
3. Tạo GitHub Release với tên đúng bằng tag, ghi chú sinh từ các commit kể từ tag trước, và đính hai file thực thi.

## Code structure

Cây thư mục đề xuất để review. Mã ứng dụng nằm trong `src/docker_ui`. Tên gói dùng dấu gạch dưới vì `docker-ui` không phải tên module Python hợp lệ. Application id và tên file phát hành vẫn là `docker-ui`.

```text
.
├── .github/workflows/ci.yml
├── .github/workflows/release.yml
├── .pre-commit-config.yaml
├── pyproject.toml
├── uv.lock
├── src/docker_ui/
│   ├── __init__.py
│   ├── __main__.py
│   ├── app.py
│   ├── logging_config.py
│   ├── settings.py
│   ├── polling.py
│   ├── shell.py
│   ├── runtime/
│   │   ├── base.py
│   │   ├── docker.py
│   │   └── podman.py
│   ├── ui/
│   │   ├── window.py
│   │   ├── connection_sidebar.py
│   │   ├── resource_tabs.py
│   │   └── charts.py
│   ├── connection/
│   ├── registry/
│   ├── image/
│   ├── container/
│   ├── volume/
│   ├── network/
│   └── system/
└── tests/
    ├── test_connection.py
    ├── test_registry.py
    ├── test_image.py
    ├── test_container.py
    ├── test_volume.py
    ├── test_network.py
    └── test_system.py
```

Mỗi gói resource có ba file: `model.py`, `service.py` và `view.py`.

- `runtime` là chỗ duy nhất gọi Docker SDK và Podman SDK. `docker.py` và `podman.py` cùng implement giao diện trong `base.py`.
- `service.py` của từng resource gọi `runtime`, không gọi SDK trực tiếp, và không import GTK.
- `view.py` là list, dialog và tab. View gọi service và không mở socket tới daemon.
- `ui` chỉ ghép cửa sổ: sidebar connection, tab resource và biểu đồ. `ui` không chứa luật xóa hay luật pull.
- `app.py` tạo `Adw.Application`, nối settings, log, poll và app shell.
- `shell.py` đăng ký StatusNotifierItem.
- `polling.py` giữ nhịp poll và đưa kết quả về main thread.
- `logging_config.py` mở file log ở `$XDG_STATE_HOME`.
- `settings.py` đọc và ghi ba mục cài đặt.
- `tests` kiểm tra model và service. Test không mở cửa sổ GTK, nên job CI không cài GTK.
