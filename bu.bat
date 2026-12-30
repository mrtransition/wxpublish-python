@echo off
chcp 65001 >nul
echo 正在打包单文件可执行文件...
python -m PyInstaller --clean --noconfirm build.spec
if errorlevel 1 (
    echo 打包失败，请先执行 pip install pyinstaller
    exit /b 1
)
echo 打包完成：dist\wxpublish.exe
echo 将 wxpublish.exe 放到任意目录双击运行，访问 http://localhost:8000
