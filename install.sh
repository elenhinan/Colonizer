#!/bin/bash

# quit if any step fail
set -e

DEBUG_MODE=0
for arg in "$@"; do
  case "$arg" in
    --debug)
      DEBUG_MODE=1
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      echo "Usage: $0 [--debug]" >&2
      exit 1
      ;;
  esac
done

install_static_assets() {
  local target_dir="$1"
  local tmp_dir
  tmp_dir=$(mktemp -d)
  trap 'rm -rf "$tmp_dir"' RETURN

  for cmd in wget unzip tar; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "Missing required tool: $cmd" >&2
      exit 1
    fi
  done

  local arch sass_arch
  arch=$(uname -m)
  case "$arch" in
    x86_64|amd64)
      sass_arch="linux-x64"
      ;;
    aarch64|arm64)
      sass_arch="linux-arm64"
      ;;
    armv7l|armhf)
      sass_arch="linux-arm"
      ;;
    *)
      echo "Unsupported architecture for dart-sass: $arch" >&2
      exit 1
      ;;
  esac

  # install bootstrap 4.6
  local bootstrap_dir="$target_dir/webdaemon/static/bootstrap"
  rm -rf "$bootstrap_dir"
  mkdir -p "$bootstrap_dir"
  wget -nv -O "$tmp_dir/bootstrap.zip" https://github.com/twbs/bootstrap/archive/v4.6.2.zip
  unzip -q "$tmp_dir/bootstrap.zip" -d "$tmp_dir"
  cp -r "$tmp_dir/bootstrap-4.6.2/dist/"* "$bootstrap_dir"
  cp -r "$tmp_dir/bootstrap-4.6.2/scss" "$bootstrap_dir"

  # install jquery
  local jquery_dir="$target_dir/webdaemon/static/jquery"
  mkdir -p "$jquery_dir"
  wget -nv -O "$jquery_dir/jquery.min.js" https://code.jquery.com/jquery-3.7.1.min.js
  wget -nv -O "$jquery_dir/jquery.js" https://code.jquery.com/jquery-3.7.1.js
  wget -nv -O "$jquery_dir/jquery.min.map" https://code.jquery.com/jquery-3.7.1.min.map

  # install fontawesome 5
  local fontawesome_dir="$target_dir/webdaemon/static/fontawesome"
  rm -rf "$fontawesome_dir"
  wget -nv -O "$tmp_dir/fontawesome.zip" https://use.fontawesome.com/releases/v5.15.4/fontawesome-free-5.15.4-web.zip
  unzip -q "$tmp_dir/fontawesome.zip" -d "$tmp_dir"
  mv "$tmp_dir/fontawesome-free-5.15.4-web" "$fontawesome_dir"

  # install jsoneditor js
  local jsoneditor_dir="$target_dir/webdaemon/static/jsoneditor"
  mkdir -p "$jsoneditor_dir/img"
  wget -nv -O "$jsoneditor_dir/jsoneditor.min.js" https://cdnjs.cloudflare.com/ajax/libs/jsoneditor/10.1.0/jsoneditor.min.js
  wget -nv -O "$jsoneditor_dir/jsoneditor.min.css" https://cdnjs.cloudflare.com/ajax/libs/jsoneditor/10.1.0/jsoneditor.min.css
  wget -nv -O "$jsoneditor_dir/jsoneditor.map" https://cdnjs.cloudflare.com/ajax/libs/jsoneditor/10.1.0/jsoneditor.map
  wget -nv -O "$jsoneditor_dir/img/jsoneditor-icons.svg" https://cdnjs.cloudflare.com/ajax/libs/jsoneditor/10.1.0/img/jsoneditor-icons.svg

  # install joystix monospace font
  local fonts_dir="$target_dir/webdaemon/static/fonts"
  mkdir -p "$fonts_dir" "$tmp_dir/joystix"
  wget -nv -O "$tmp_dir/joystix.zip" "https://dl.dafont.com/dl/?f=joystix"
  unzip -q "$tmp_dir/joystix.zip" -d "$tmp_dir/joystix"
  local joystix_otf
  joystix_otf=$(find "$tmp_dir/joystix" -type f -iname '*.otf' | head -n 1)
  if [ -z "$joystix_otf" ]; then
    echo "Failed to find .otf file in joystix archive" >&2
    exit 1
  fi
  cp "$joystix_otf" "$fonts_dir/joystix_monospace.otf"

  # install sass
  local sass_dir="$target_dir/sass"
  rm -rf "$sass_dir"
  wget -nv -O "$tmp_dir/dart-sass.tar.gz" "https://github.com/sass/dart-sass/releases/download/1.77.5/dart-sass-1.77.5-${sass_arch}.tar.gz"
  tar -xzf "$tmp_dir/dart-sass.tar.gz" -C "$tmp_dir"
  mv "$tmp_dir/dart-sass" "$sass_dir"

  # compile css
  (
    cd "$target_dir/webdaemon/static"
    "$sass_dir/sass" scss/bs_theme.scss css/bootstrap_themed.css
  )
}

install_odbc_driver() {
  local sudo_cmd=""
  if [ "$EUID" -ne 0 ]; then
    sudo_cmd="sudo"
  fi

  local missing_pkgs=()
  for pkg in unixodbc unixodbc-dev odbcinst libgl1 curl gnupg wget unzip; do
    if ! dpkg -s "$pkg" >/dev/null 2>&1; then
      missing_pkgs+=("$pkg")
    fi
  done

  local need_msodbcsql=0
  if ! dpkg -s msodbcsql18 >/dev/null 2>&1; then
    need_msodbcsql=1
  fi

  if [ "${#missing_pkgs[@]}" -eq 0 ] && [ "$need_msodbcsql" -eq 0 ]; then
    echo "ODBC driver (msodbcsql18) and required libraries are already installed."
    return 0
  fi

  if [ "${#missing_pkgs[@]}" -gt 0 ]; then
    echo "Installing required libraries: ${missing_pkgs[*]}"
    $sudo_cmd apt-get update
    $sudo_cmd apt-get install -y --no-install-recommends "${missing_pkgs[@]}"
  fi

  if [ "$need_msodbcsql" -eq 1 ]; then
    echo "Installing Microsoft ODBC Driver 18 for SQL Server (msodbcsql18)..."
    local os_id="debian"
    local os_ver="12"
    if [ -r /etc/os-release ]; then
      # shellcheck disable=SC1091
      . /etc/os-release
      os_id="${ID:-debian}"
      os_ver="${VERSION_ID:-12}"
    fi

    local repo_url=""
    if [ "$os_id" = "ubuntu" ]; then
      if curl -fsI "https://packages.microsoft.com/config/ubuntu/${os_ver}/prod.list" >/dev/null 2>&1; then
        repo_url="https://packages.microsoft.com/config/ubuntu/${os_ver}/prod.list"
      else
        repo_url="https://packages.microsoft.com/config/ubuntu/24.04/prod.list"
      fi
    else
      if curl -fsI "https://packages.microsoft.com/config/debian/${os_ver}/prod.list" >/dev/null 2>&1; then
        repo_url="https://packages.microsoft.com/config/debian/${os_ver}/prod.list"
      else
        repo_url="https://packages.microsoft.com/config/debian/12/prod.list"
      fi
    fi

    {
      curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor
      curl -fsSL https://packages.microsoft.com/keys/microsoft-2025.asc | gpg --dearmor
    } | $sudo_cmd tee /usr/share/keyrings/microsoft-prod.gpg >/dev/null
    curl -fsSL "$repo_url" | $sudo_cmd tee /etc/apt/sources.list.d/mssql-release.list >/dev/null
    $sudo_cmd apt-get update
    $sudo_cmd ACCEPT_EULA=Y apt-get install -y msodbcsql18
  fi
}

if [ "$DEBUG_MODE" -eq 1 ]; then
  INSTALL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  echo "Installing debug dependencies and static assets into $INSTALL_DIR"
  install_odbc_driver
  install_static_assets "$INSTALL_DIR"
  echo "Debug setup complete."
  exit 0
fi

INSTALL_DIR=/app/Colonizer
echo Installing into $INSTALL_DIR

# check if root
if [ "$EUID" -ne 0 ]
  then echo "Please run as root"
  exit 1
fi

# update apt
apt update
apt install upgrade -y

# install via apt
apt install -y --no-install-recommends python3-virtualenv libgl1
apt install -y --no-install-recommends unixodbc unixodbc-dev odbcinst git wget unzip
apt install -y --no-install-recommends libcamera-dev libcap-dev
apt install -y --no-install-recommends nginx supervisor redis watchdog chrony

# clone source code from git
git clone https://github.com/elenhinan/Colonizer.git $INSTALL_DIR

# install python packages
apt install -y --no-install-recommends python3-libcamera python3-kms++
cd $INSTALL_DIR
python3 -m venv --system-site-packages venv
source venv/bin/activate
pip install --upgrade pip
pip install -r webdaemon/requirements.txt
pip install -r hwlayer/requirements.txt

# setup nginx and supervisor
cp -rv $INSTALL_DIR/install/etc/* /etc/
rm /etc/nginx/sites-enabled/default
systemctl stop nginx
systemctl disable nginx

# enable SPI
#raspi-config

# download and compile freetds (more recent version)
cd /tmp
wget -nv http://ftp.freetds.org/pub/freetds/stable/freetds-patched.tar.gz
tar -zxvf freetds-patched.tar.gz
rm freetds-patched.tar.gz
cd freetds-*
./configure --prefix=/usr --sysconfdir=/etc --with-unixodbc=/usr --with-tdsver=7.4
make
sudo make install
cd samples
sudo odbcinst -i -d -f unixodbc.freetds.driver.template

# install static assets and compile css
install_static_assets "$INSTALL_DIR"

# create folder for smb share
mkdir -p /mnt/data

# setup auto-remount in crontab
crontab -e
add "*/1 * * * * grep -q "/mnt/data" /proc/mounts || mount /mnt/data"
echo "#//yourfileserver/sharename  /mnt/data      cifs    uid=colonizer,iocharset=utf8,file_mode=0700,dir_mode=0700,noserverino,credentials=/home/colonizer/.smbcredentials    0    0" >> /etc/fstab
echo "domain=\nusername=<username>\npassword=<password>" >> ~/.smbcredentials

# setup watchdog
apt install watchdog
cd $INSTALL_DIR
chown root:root /etc/watchdog.conf repair.sh
chmod +554 repair.sh
systemctl enable watchdog

# set permissions
chown colonizer:www-data /mnt/data
chmod 770 /mnt/data
chown colonizer:www-data -R $INSTALL_DIR
find $INSTALL_DIR/webdaemon/static -type f -exec chmod 640 {} \;
find $INSTALL_DIR/webdaemon/static -type d -exec chmod 750 {} \;

# add user colonizer to board GPIOs and camera
usermod -a -G gpio colonizer
usermod -a -G video colonizer

# install microsoft ODBC driver
install_odbc_driver

# setup chrony NTP relay helper and restricted sudoers rule
install -o root -g root -m 755 "$INSTALL_DIR/install/usr/local/sbin/colonizer-set-ntp" /usr/local/sbin/colonizer-set-ntp
chown root:root /etc/sudoers.d/colonizer-ntp
chmod 440 /etc/sudoers.d/colonizer-ntp
visudo -cf /etc/sudoers.d/colonizer-ntp
systemctl enable chrony
systemctl restart chrony
