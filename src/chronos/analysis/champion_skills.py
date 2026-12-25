"""챔피언별 스킬 역할: 제압 / 이동 / 방어.

Riot 설명의 낱말만으로는 아리 매혹처럼 빠지거나 카직스 "공포 감지"처럼 잘못 잡혀서 직접 적었다.
제압은 상대가 움직이지 못하거나 밀리는 효과, 방어는 보호막·피해 감소·지정 불가다. 둔화는 넣지 않는다.
사람 두 명의 교차 검수 전이다. 표에 없는 새 챔피언은 설명의 낱말로 분류한다.
"""

_TABLE = """
Aatrox QW/E/;Ahri E/R/;Akali /ER/W;Akshan /E/;Alistar QW/W/R;Ambessa R/R/W;Amumu QR/Q/;Anivia Q//
Annie //E;Aphelios //;Ashe R//;AurelionSol R/W/;Aurora /WER/W;Azir R/E/E;Bard QR//;Belveth W/Q/E
Blitzcrank QE//;Brand Q//;Braum R/W/E;Briar QER/Q/E;Caitlyn W/E/;Camille E/ER/;Cassiopeia R//
Chogath Q//;Corki /W/;Darius E//;Diana R/E/W;Draven E//;DrMundo //;Ekko W/ER/W;Elise E//;Evelynn W/ER/
Ezreal /E/;Fiddlesticks Q//;Fiora W/Q/W;Fizz R/QE/E;Galio WER/E/W;Gangplank //;Garen //W;Gnar WR/E/
Gragas ER/E/W;Graves /E/;Gwen /E/W;Hecarim ER/R/;Heimerdinger E//;Hwei E//W;Illaoi /W/;Irelia E/Q/W
Ivern Q//E;Janna QR//E;JarvanIV Q/QR/W;Jax E/Q/E;Jayce E/Q/;Jhin W//;Jinx E//;Kaisa /R/;Kalista R//
Karma W//E;Karthus //;Kassadin /R/Q;Katarina /E/;Kayle //R;Kayn /Q/R;Kennen /E/;Khazix /E/R;Kindred /Q/R
Kled Q/E/;KogMaw //;KSante QWR/E/W;Leblanc E/W/;LeeSin R/QW/W;Leona QR/E/W;Lillia R//;Lissandra WR/E/R
Lucian /E/;Lulu WR//E;Lux Q//W;Malphite R/R/;Malzahar R//;Maokai QWR/W/;MasterYi /Q/QW;Mel E//W
Milio Q//E;MissFortune //;MonkeyKing R/WE/W;Mordekaiser E//W;Morgana QR//E;Naafiri /ER/;Nami QR//
Nasus //R;Nautilus QR/Q/W;Neeko ER//;Nidalee /W/;Nilah R/E/W;Nocturne E/R/W;Nunu WE//;Olaf //W
Orianna R//E;Ornn ER/E/;Pantheon W/W/E;Poppy ER/E/;Pyke QE/E/;Qiyana R/E/;Quinn E/E/;Rakan WR/WE/
Rammus QER/QR/W;RekSai W/E/;Rell QWR/W/;Renata QR//E;Renekton W/E/;Rengar E//W;Riven QW/QE/E;Rumble //W
Ryze W//;Samira /E/W;Sejuani QER/Q/;Senna W//;Seraphine ER//W;Sett ER//W;Shaco W/Q/R;Shen E/E/W
Shyvana R/R/W;Singed E//;Sion QR/R/W;Sivir //E;Skarner ER/E/W;Smolder /E/;Sona R//W;Soraka E//;Swain E//
Sylas E/WE/;Syndra E//;TahmKench QW/W/E;Taliyah WE//;Talon /QE/R;Taric E//W;Teemo //;Thresh QE//W
Tristana R/W/;Trundle E//;Tryndamere /E/R;TwistedFate W//;Twitch //Q;Udyr E//W;Urgot ER/E/E;Varus R//
Vayne E/Q/;Veigar E//;Velkoz E//;Vex /R/W;Vi QR/QR/;Viego W/WR/;Viktor W//Q;Vladimir //W;Volibear Q/R/E
Warwick ER/QR/E;Xayah E//R;Xerath E//;XinZhao QR/E/R;Yasuo QR/E/W;Yone QR/R/W;Yorick //;Yunara /E/
Yuumi /W/E;Zac QER/E/;Zed /WR/R;Zeri /E/;Ziggs W/W/;Zilean Q//R;Zoe E/R/;Zyra ER//
"""

# 챔피언 → (제압, 이동, 방어) 스킬 칸
ROLES: dict[str, tuple[frozenset[int], ...]] = {}
for _entry in _TABLE.replace("\n", ";").split(";"):
    if _entry.strip():
        _name, _slots = _entry.strip().split(" ", 1)
        ROLES[_name.lower()] = tuple(
            frozenset("QWER".index(c) for c in part) for part in _slots.split("/")
        )
