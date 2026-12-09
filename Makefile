# true-date - install helper.  (No build step: it is a single Python script.)
#   make install                 -> ~/.local/bin/true-date
#   make install PREFIX=/usr/local   (needs sudo)
#   make uninstall
#   make test
PREFIX ?= $(HOME)/.local
BINDIR ?= $(PREFIX)/bin

.PHONY: install uninstall test

install:
	install -Dm755 true-date $(DESTDIR)$(BINDIR)/true-date
	@echo "Installed $(DESTDIR)$(BINDIR)/true-date"
	@echo "Run 'true-date' to start setup (make sure $(BINDIR) is on your PATH)."

uninstall:
	rm -f $(DESTDIR)$(BINDIR)/true-date
	@echo "Removed. Your config (~/.config/true-date/) was left alone."

test:
	python3 tests/test_true_date.py
