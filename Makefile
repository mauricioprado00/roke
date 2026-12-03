PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
PAMDIR ?= /etc/pam.d

.PHONY: install uninstall test

# /etc/pam.d/roke is installed only if it is missing, so local changes to it
# survive a reinstall, and is skipped when /etc/pam.d is not writable (an
# install into ~/.local without sudo); PAM then uses its "other" service.
install:
	install -Dm755 roke $(DESTDIR)$(BINDIR)/roke
	ln -sf roke $(DESTDIR)$(BINDIR)/fuzke
	@if [ -e "$(DESTDIR)$(PAMDIR)/roke" ]; then \
		echo "keeping the existing $(PAMDIR)/roke"; \
	elif [ -n "$(DESTDIR)" ] || [ -w "$(PAMDIR)" ]; then \
		install -Dm644 pam/roke $(DESTDIR)$(PAMDIR)/roke && echo "installed $(PAMDIR)/roke"; \
	else \
		echo "skipping $(PAMDIR)/roke (not writable): PAM's other service will be used"; \
	fi

uninstall:
	rm -f $(DESTDIR)$(BINDIR)/roke $(DESTDIR)$(BINDIR)/fuzke
	@if [ -e "$(DESTDIR)$(PAMDIR)/roke" ] && [ -w "$(DESTDIR)$(PAMDIR)" ]; then \
		rm -f $(DESTDIR)$(PAMDIR)/roke && echo "removed $(PAMDIR)/roke"; \
	fi

test:
	python3 -m unittest discover tests
