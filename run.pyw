import sys
if "--off" in sys.argv:                       # быстрый путь без загрузки Qt: важно при завершении Windows
    from g435.cli import off
    sys.exit(off())
from g435.app import main
sys.exit(main())
