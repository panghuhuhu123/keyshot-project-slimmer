# 减面引擎

meshoptimizer v0.25，作者 Arseny Kapoulkine。原始代码来自 https://github.com/zeux/meshoptimizer/tree/v0.25/src ，随程序打包 MIT 许可 meshopt-license.md。Windows x64 使用 Zig 0.13.0 编译。已打包 DLL 供离线使用。

在项目根目录，将该版本的 simplifier.cpp 与 meshoptimizer.h 放入 src/.build/meshopt，核对 SHA-256 后运行以下 PowerShell 命令。将编译产物复制到 src/native 后重新打包。构建产物可能因工具链或时间戳而改变。

- simplifier.cpp  A92ACA2FA4A0E8E1ACA91DBDD23B1C92A1EC2FF748A0827CE47CC8FB940477E8
- meshoptimizer.h  C896A6D31DAE787202172098E560EEEF7780519E5CA085CF1A03E3F07EF0BB8A

```powershell
& 'src/.build/zig/ziglang/zig.exe' c++ -O2 -g0 -s -DNDEBUG '-DMESHOPTIMIZER_API=__declspec(dllexport)' -fno-exceptions -fno-rtti -shared -o src/.build/meshopt/meshopt.dll src/.build/meshopt/simplifier.cpp
```

发布前用 EXE 的 --self-test 检查符号加载，再用测试副本核对所选网格及未选网格。
