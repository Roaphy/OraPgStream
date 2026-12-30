%global debug_package %{nil}

Name:           orapgstream
Version:        2.3
Release:        1%{?dist}
Summary:        Oracle to PostgreSQL change data capture with a web GUI

License:        Apache-2.0
URL:            https://github.com/Roaphy/OraPgStream
Source0:        %{name}-%{version}.tar.gz

BuildRequires:  golang >= 1.22
Requires:       python3 >= 3.10
Requires:       /usr/bin/sqlite3
Requires:       systemd
Requires:       sudo

%description
OraPgStream streams committed INSERT, UPDATE, and DELETE changes from Oracle
to PostgreSQL using Oracle LogMiner. It ships a Go web GUI for monitoring and
administration and a Python CDC engine.

%prep
%setup -q

%build
CGO_ENABLED=0 go build -o orapgstream-gui ./cmd/gui

%install
install -d %{buildroot}/opt/%{name}/bin
install -d %{buildroot}/opt/%{name}/engine
install -m 0755 orapgstream-gui %{buildroot}/opt/%{name}/bin/orapgstream-gui
cp -a internal/cleanroom/. %{buildroot}/opt/%{name}/engine/

install -d %{buildroot}/etc/%{name}
install -m 0640 packaging/config.yaml %{buildroot}/etc/%{name}/config.yaml
install -m 0640 packaging/orapgstream.env.example %{buildroot}/etc/%{name}/orapgstream.env.example

install -d %{buildroot}/usr/lib/systemd/system
install -m 0644 packaging/orapgstream.service %{buildroot}/usr/lib/systemd/system/orapgstream.service
install -m 0644 packaging/orapgstream-gui.service %{buildroot}/usr/lib/systemd/system/orapgstream-gui.service

install -d %{buildroot}/etc/sudoers.d
install -m 0440 packaging/orapgstream.sudoers %{buildroot}/etc/sudoers.d/orapgstream

install -d %{buildroot}/var/lib/%{name}/state
install -d %{buildroot}/var/log/%{name}

%pre
getent group %{name} >/dev/null || groupadd -r %{name}
getent passwd %{name} >/dev/null || useradd -r -g %{name} -d /var/lib/%{name} -s /sbin/nologin %{name}

%post
systemctl daemon-reload >/dev/null 2>&1 || :
if [ ! -f /etc/%{name}/orapgstream.env ]; then
    install -m 0600 -o root -g %{name} /etc/%{name}/orapgstream.env.example /etc/%{name}/orapgstream.env
fi
chown -R %{name}:%{name} /var/lib/%{name} /var/log/%{name}
chmod 0640 /etc/%{name}/config.yaml
chown root:%{name} /etc/%{name}/config.yaml

%preun
if [ $1 -eq 0 ]; then
    systemctl stop orapgstream orapgstream-gui >/dev/null 2>&1 || :
    systemctl disable orapgstream orapgstream-gui >/dev/null 2>&1 || :
fi

%postun
systemctl daemon-reload >/dev/null 2>&1 || :

%files
%license LICENSE
%doc README.md
/opt/%{name}/bin/orapgstream-gui
/opt/%{name}/engine
%config(noreplace) /etc/%{name}/config.yaml
/etc/%{name}/orapgstream.env.example
/usr/lib/systemd/system/orapgstream.service
/usr/lib/systemd/system/orapgstream-gui.service
/etc/sudoers.d/orapgstream
%attr(0750,%{name},%{name}) /var/lib/%{name}
%attr(0750,%{name},%{name}) /var/lib/%{name}/state
%attr(0750,%{name},%{name}) /var/log/%{name}