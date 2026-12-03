@echo off
rem The C# window, compiled with the C# compiler every Windows 10 and 11 has (.NET Framework 4.8): nothing to install. make_app.py does the
rem same for a release; this is for trying it from the source, where it starts builder\app.py --service with Python.
set FW=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319
cd /d "%~dp0"
"%FW%\csc.exe" /nologo /target:winexe /optimize+ /warn:3 /out:"3Dii U Builder (C#).exe" ^
  /r:"%FW%\WPF\PresentationFramework.dll" /r:"%FW%\WPF\PresentationCore.dll" /r:"%FW%\WPF\WindowsBase.dll" ^
  /r:"%FW%\System.Xaml.dll" /r:"%FW%\System.Web.Extensions.dll" /r:"%FW%\System.Windows.Forms.dll" /r:"%FW%\System.Core.dll" ^
  /r:"%FW%\WPF\UIAutomationProvider.dll" /r:"%FW%\WPF\UIAutomationTypes.dll" ^
  Bridge.cs Ui.cs Styles.cs MainWindow.cs Pages.cs Extras.cs
