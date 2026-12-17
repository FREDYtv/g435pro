"""Задача планировщика Windows, срабатывающая по событию «начато завершение работы» (System, User32, EventID 1074).
Не зависит от самого трей-приложения: запускает `G435Pro.exe --off`, пока Windows ещё закрывает программы.
Установка:  G435Pro.exe --install-shutdown-task      Удаление:  G435Pro.exe --remove-shutdown-task
Права администратора не нужны (задача от имени текущего пользователя)."""
import os
import subprocess
import sys
import tempfile

from .power import log

NAME = "G435ProShutdownOff"
XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Выключает наушники G435 при завершении работы Windows</Description></RegistrationInfo>
  <Triggers>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="System"&gt;&lt;Select Path="System"&gt;*[System[Provider[@Name='User32'] and EventID=1074]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
    </EventTrigger>
  </Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT1M</ExecutionTimeLimit>
    <Hidden>true</Hidden>
  </Settings>
  <Actions Context="Author"><Exec><Command>{cmd}</Command><Arguments>{args}</Arguments></Exec></Actions>
</Task>
"""


def _esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _command():
    if getattr(sys, "frozen", False):
        return sys.executable, "--off"
    return sys.executable.replace("python.exe", "pythonw.exe"), f'"{os.path.abspath(sys.argv[0])}" --off'


def install():
    cmd, args = _command()
    path = os.path.join(tempfile.gettempdir(), "g435pro_task.xml")
    with open(path, "w", encoding="utf-16") as f:
        f.write(XML.format(cmd=_esc(cmd), args=_esc(args)))
    r = subprocess.run(["schtasks", "/Create", "/TN", NAME, "/XML", path, "/F"], capture_output=True, text=True,
                       creationflags=0x08000000)
    log(f"shutdown-task install: код {r.returncode} {r.stdout.strip()} {r.stderr.strip()}")
    return r.returncode


def remove():
    r = subprocess.run(["schtasks", "/Delete", "/TN", NAME, "/F"], capture_output=True, text=True, creationflags=0x08000000)
    log(f"shutdown-task remove: код {r.returncode}")
    return r.returncode
