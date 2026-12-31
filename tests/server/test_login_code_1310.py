"""#1310: code that only names a password is no secret in a tool call's arguments, and a value after such a label still is.
Two tables of what the screen holds, and a short one of what it does not tell apart, on purpose: it is a screen for slips and
not a wall. The values are made up, and none has the shape of a provider's key."""
import time

import pytest
from sqlalchemy import select

from arslan.companion import content_policy
from server.db.models import ArslanMessage
from tests.server.test_memory_multiturn_runtime import runtime  # noqa: F401  (the fixture)

CODE = {
    "Django": [
        "password = models.CharField(max_length=128)",
        'password = models.CharField(_("password"), max_length=128, help_text="At least 8 characters")',
        "password = forms.CharField(widget=forms.PasswordInput, min_length=8)",
        "password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control', 'size': 32}))",
        "password = serializers.CharField(write_only=True, required=True, validators=[validate_password])",
        'password = self.cleaned_data.get("password1")',
        "user = authenticate(username=username, password=password, backend=None)",
        "extra_kwargs = {'password': {'write_only': True, 'min_length': 8}}",
        "    if password != self.cleaned_data['password2']: raise ValidationError('Passwords do not match!')"],
    "SQLAlchemy, FastAPI": [
        "password: Mapped[str] = mapped_column(String(128), nullable=False)",
        "password = Column(String(255), nullable=False)", "hashed_password = Column(String(60))",
        "password: str = Field(min_length=8, max_length=72)", "password: SecretStr = Field(..., min_length=8)",
        "password: Annotated[str, Form(min_length=8)]", "password: str | None = None  # 8 or more",
        "def login(username: str, password: str, attempts: int = 3) -> bool:", "api_key: str = Depends(api_key_header)",
        'access_token = create_access_token(data={"sub": user.email}, expires_delta=timedelta(minutes=30))',
        "password = hashlib.sha256(password.encode()).hexdigest()", "api_key = secrets.token_urlsafe(32)"],
    "zod, yup": [
        "password: z.string().min(8)", "password: z.string().min(8).max(72),",
        "password: z.string().min(8, { message: 'At least 8 characters' }),",
        "  password: yup.string().min(8, 'Too short').required('Required'),",
        "const schema = z.object({ email: z.string().email(), password: z.string().min(12) });",
        "password: Joi.string().min(8).max(30).required(),", "password: { type: String, required: true, minlength: 8 },",
        "confirmPassword: z.string().refine((v) => v.length >= 8),"],
    "React": [
        'const [password, setPassword] = useState("");',
        '<input type="password" name="password" value={password} minLength={8} />',
        '<Input {...register("password", { required: true, minLength: 8 })} />',
        "body: JSON.stringify({ email, password }),", "const { password = '' } = values;",
        'errors.password = "Must be at least 8 characters";', "initialValues={{ email: '', password: '' }}",
        "password: passwordValidationSchema,", "const password: string | undefined = form.password?.value;",
        "data.password === data.confirmPassword && data.age >= 18", "const apiKey = process.env.API_KEY!;",
        'apiKey: import.meta.env.VITE_MAPS_KEY ?? "",'],
    "Rails, Laravel": [
        "validates :password, length: { minimum: 8, maximum: 72 }", "password: params[:password],",
        "User.new(email: params[:email], password: params[:password])", "<%= f.password_field :password, minlength: 8 %>",
        "password: <%= ENV['DB_PASSWORD'] %>", "'password' => 'required|string|min:8|confirmed',",
        "'password' => Hash::make($request->password),", "$table->string('password', 60);",
        "password: ENV.fetch('DB_PASSWORD') { 'postgres' },"],
    "Go, Rust": [
        'Password string `json:"password" validate:"required,min=8,max=72"`', 'password := r.FormValue("password")',
        'password := os.Getenv("DB_PASSWORD")', "Password: hashedPassword[:],", "pub password: Option<String>,",
        'let password = env::var("DB_PASSWORD")?;'],
    "SwiftUI, Kotlin": [
        '@State private var password = ""', '@State private var password: String = ""',
        'SecureField("Password", text: $password)', 'Button("Sign in") { signIn(email: email, password: password) }',
        ".disabled(password.count < 8)", "let password: String?", "vm.login(password: $viewModel.password)",
        "val password: String = binding.password.text.toString()"],
    "SQL": [
        "password VARCHAR(255) NOT NULL,", "password_hash CHAR(60) NOT NULL",
        "ALTER TABLE users ADD COLUMN password varchar(128);", "UPDATE users SET password = $1 WHERE id = $2;",
        "SELECT id FROM users WHERE email = ? AND password = ? LIMIT 1;", "SET password = :password WHERE id = 5",
        "password = %(password)s AND active = 1", "INSERT INTO users (password) VALUES (@password)"],
    "YAML, .env.example, compose": [
        "password: ${DB_PASSWORD}", "password: ${DB_PASSWORD:-}", "password: ${{ secrets.DB_PASSWORD }}",
        'password: "{{ vault_db_password }}"', "password: *db_password",
        "password:\n  type: string\n  minLength: 8\n  maxLength: 72",
        "password:\n  secretKeyRef:\n    name: db\n    key: password",
        "password: { type: string, format: password, minLength: 8 }", "DB_PASSWORD=changeme", "DB_PASSWORD=<your password>",
        "API_KEY=your-api-key-here", "API_KEY=   # 32 characters, from the dashboard", "API_KEY=$(openssl rand -hex 32)",
        "MYSQL_PASSWORD=$MYSQL_PASSWORD docker run -p 3306:3306 mysql:8", '"password": {"type": "string", "minLength": 8},'],
    "translations": [
        '"password": "Password",', '"password": "Password (at least 8 characters)",', '"password": "密码（至少 8 位）",',
        '"password": "Contraseña (mín. 8 caracteres)",', '"password": "Passwort (mindestens 8 Zeichen)",',
        '"password": "Mot de passe (8 caractères minimum)",', '"enterPassword": "Enter your password…",',
        '"forgotPassword": "Forgot your password?",', '"wrongPassword": "Wrong password! Try again in 5 minutes.",'],
    "tests": [
        'client.login(username="ada", password="not-a-real-password")', 'password="testpass123"',
        "password: 'example-password'", 'password = "dummy-password-1"', 'api_key="test-key"', 'password="placeholder"',
        "password = 'fake_password'", 'assert user.password != "x"', 'API_KEY = "REPLACE_ME"', 'password: "xxxxxxxx"',
        'monkeypatch.setenv("OPENAI_API_KEY", "invented-secret-value")'],
    "prose": [
        "Password: at least 12 characters, one digit", "The password is reset after 3 attempts.",
        "The API key is stored in the keychain of macOS 26.", "The password is 8 characters or more.",
        "API key: see section 4.2 of the docs", "API key是用来签名请求的", "密码是必填项", "API key: ✅ configured", "密钥：存在 1Password 里",
        "- Password: stored as an argon2 hash, never in plain text", "| password | string | 8-72 characters |"],
    "signatures, types, constants": [
        "async def fetch_models(provider: str, base_url: str, api_key: str, *, timeout: float = 5):",
        "    def __init__(self, api_key: str, **_: object) -> None:", "resetAccessToken: () =>",
        "pub const TCP_FASTOPEN_NO_COOKIE: u32 = 34;", "lpszpassword : windows_sys::core::PCWSTR, dwlogontype : u32,",
        "Password = 1 << 13"],
    "code that uses one": [
        "if self.current_tokens and self.current_tokens.access_token:  # pragma: no branch",
        'if request.token_type_hint == "refresh_token":  # pragma: no cover', 'password = password.encode("utf-8")',
        'password = (password + "\\x00").encode("utf-8")', 'await websocket.send_text(f"Session cookie is: {session}")',
        "it('falls back to an empty string when search_api_key is absent', () => {", 'llm_api_key: "sk-ant-••••••••",',
        'fields = ["password", "base64"]', '("com.1password.1password", "1Password"),'],
    "sentences that name one": [
        "The password is old: nobody has touched it since we moved on September 12, 1998.",
        "The password is old. It was in 1998.", "Steps to get an API key:\n1. Sign in.\n2. Open the billing page.",
        "**无需登录/无验证码：**\nhttps://example.test/api/items?page=1"],
    "documentation": [
        "# in words the redaction above doesn't know (`api_key=`, a path).",
        "password: Available when the address contains `User Information`_.",
        "Sets an appropriate 'Cookie:' HTTP header on the `Request`."],
}
_LINES = [(kind, line) for kind, lines in CODE.items() for line in lines]

SECRETS = {
    "a symbol outside ASCII": [
        "password: sunshine€", "password: summer§", 'password: "sunshine£"', "password: sun★shine", "passwd=letmein©",
        "密码：阳光沙滩€", "password: sunshine🔥", "password: gar†en", "api key: sesame¢"],
    "English name, Chinese word": [
        "password是hunter22", "password 是 hunter22", "API key为Tp886612", "我的 password 是：hunter22", "api key 是 Tp886612",
        "passwd是letmein!", "access token是Tp886612"],
    "in code": [
        'password = "hunter22"', 'password := "hunter22"', 'let password: String = "Hunter22!"',
        'password: str = "Tp886612"', 'data["password"] = "Tp886612"', 'if password == "Tp886612":',
        'password = os.getenv("DB_PASSWORD", "Tp886612")', 'const password = process.env.DB_PASSWORD || "Tp886612!";',
        "password: ${DB_PASSWORD:-Tp886612}", 'client.login(username="ada", password="Tp886612")',
        "{ email: 'a', password: 'Tp886612' }", "password:\n  Tp886612", '<input name="x" password="Tp886612" />',
        'password: z.string().default("Tp886612")', "password: 'Tp886612', // the test account",
        "DB_PASSWORD=Tp886612\nDB_PORT=5432", 'password = "Tp886612" if debug else None', "password=Tp886612&user=ada",
        'os.environ.get("DB_PASSWORD", "Tp886612")', 'password = os.getenv("X", "Tp886612")', "password: changeme123"],
    "near a shape of code": [
        "password: Summer(2024)", "password: Summer(2024)!", "password: hunter22(x)", "password: Tp886612.string",
        "password: a.b!c9", "password: {Tp886612}", "password: (home) Tp886612", "password: Winter.is(coming9)",
        "password: $ummer.2024", "password: sunshine+22", "password: sun|shine!", "password: x=Tp886612",
        "password: summer.min(8)!", "password: letmein!", "password: test1234", "password: password123",
        "password: Example2024!"],
    "prose around one": [
        "Password: Tp886612 (at least 8 characters)", "密码：Tp886612，至少8位", "The password is Tp886612 and it is required"],
    "a sign that code uses too": [
        "password: [banana]", "password: {Anna}", 'password = "{Football}"', "password=tiger{", "password: Otto{qwerty",
        'password = ",hunter2"', "password: ')Qwerty7'", 'password = "Master/WINTER"', 'password = "monkey%summer"',
        "DB_PASSWORD=*River", "password: Battery.Monkey9", 'password = "^xwE7s{}{K-P"', "password=Lw;6=-@N%8RE",
        "password: &Horse", "password: $horse,9", "password: User()}x", "password: $tiger!", "password: ${PGPASS:-Tp886612}",
        'password = "test-1234567"', "password: test123", "my password is Tiger#Moon", "password: /banana/7"],
    "under its label": [
        "Password:\n12345678", "my password is\nTiger-9", "Password:\nhttps://anna:tiger9@db.example/",
        "The password is tiger! 9"],
    "a name with a number in brackets": [
        "password: Summer(2024)", "password = hunter22()", "password: {Tp886612}", "password: ${Tp886612}",
        "password: user.name[2024]"],
    "near what is let through": [
        'password: "length(1234)"', "password: Mytext(2024)", "password: my-password-12", "password: test-password-20240611", "access_token=login(user=bob,password=20240612)"],
}
_VALUES = [(kind, line) for kind, lines in SECRETS.items() for line in lines]

#: Not told apart, on purpose. Telling them apart took ten times the patterns. Refused, though it is code or prose:
STILL_REFUSED = {
    "as before #1310": [
        "password: &str,", "pub Password: *mut u8,", "password = password[:72]",
        "BasicAuth(username=auth[0], password=auth[1])", "user_password = rc4_decrypt(rc4_key, o_entry)",
        "password = crypt($1, gen_salt('bf', 8))", "password: !vault |", "Password: 8-20 characters",
        "resetAccessToken: (...args: unknown[]) => reset(...args),"],
}
#: Let through, though it may be a password.
LET_THROUGH = {
    "written like code, caught before #1310": [
        "password: length(1234)", "password: Summer(year=2024)", "password: Moon(sun=rise,", "password: %MyPassword",
        "password: test-password-12"],
    "passed before #1310 as well": [
        "password: correct horse 9", "password: it is hunter22, keep it", "password: ['Tp886612'],",
        'password: { value: "Tp886612" }', "password:\n  value: Tp886612", "**Password:**\nhunter22",
        "password = decrypt('Tp88!6612')", 'password1 = "Tp886612"', 'DB_PASSWORD_PROD = "Tp886612"'],
}


def _ids(rows):
    return [f"{kind} {n}" for n, (kind, _) in enumerate(rows)]


@pytest.mark.parametrize("kind, line", _LINES, ids=_ids(_LINES))
def test_an_everyday_line_is_no_secret(kind, line):
    for args in ({"content": line}, {"content": f"before\n{line}\nafter\n"}, {"old_string": "x", "new_string": f"    {line}"}):
        assert content_policy.secret_kind(args) is None, args
        assert not content_policy.contains_secret_data(args)


@pytest.mark.parametrize("kind, line", _VALUES, ids=_ids(_VALUES))
def test_a_value_that_looks_real_is_caught(kind, line):
    for text in (line, f"before\n{line}\nafter\n", f"    {line}", f"password: String(255)\n{line}"):
        assert content_policy.secret_kind({"content": text}) == content_policy._LABELLED_KIND, text
        assert content_policy.contains_secret(text)


def test_what_is_not_told_apart_on_purpose():
    for lines, caught in ((STILL_REFUSED, True), (LET_THROUGH, False)):
        for line in (line for of_kind in lines.values() for line in of_kind):
            assert content_policy.contains_secret(line) is caught, line


#: Asked every day, and no secret in one of them. A label and "is" is how a question about it begins.
QUESTIONS = [
    "API key是放在哪里的？", "API key 是什么意思？能解释一下吗", "我的 api key 是不是过期了？", "帮我看看 DeepSeek 的 API key是不是填错了",
    "password为空时登录页会报错，帮我修一下", "登录接口的 password 是明文传的吗", "为什么 password 是必填的？", "把 password 为空的情况也处理一下",
    "access token为什么半小时就过期？", "refresh token是做什么用的", "access token 是存在钥匙串里还是文件里？", "如果 api_key 为空就用本地模型",
    "password为null时会怎样？", "密码是放在哪里的？", "令牌为什么会过期？", "密码是放在哪里的？我忘了。", "密码是放在哪里的?我忘了,帮我找找.", "密码是苹果",
    "验证码是六位数字", "密码是芝麻开门", "密码是芝麻开门！", "密码是“芝麻开门”（不是真的）", "把 cookie 为空的情况也处理一下", "密码为null！怎么办", "The cookie is HTTP2-only",
    "The API key is stored where?", "The password is required, show an error"]


@pytest.mark.parametrize("words", QUESTIONS)
def test_a_question_about_a_password_is_no_credential(words):
    assert not content_policy.contains_credential(words) and not content_policy.contains_secret(words)
    assert content_policy.masked(words) == content_policy.without_credentials(words) == words


async def test_a_question_about_a_password_reaches_the_model_and_is_kept(runtime, execution_db):  # noqa: F811
    for n, words in enumerate((QUESTIONS[0], QUESTIONS[4], QUESTIONS[12], QUESTIONS[13], QUESTIONS[14], QUESTIONS[-2])):
        asked = await runtime(f"question-{n}", words)
        assert any(words in str(request["user"]) for request in asked), words
        async with execution_db() as db:
            kept = (await db.scalars(select(ArslanMessage).where(ArslanMessage.conversation_id == f"question-{n}"))).all()
        assert words in [message.content for message in kept], words


@pytest.mark.parametrize("words", [
    "密码是hunter22", "密码：sunshine", "密码: sunshine", "令牌为 Tp886612", "cookie是letmein!", "password是hunter22", "API key 是 Tp886612",
    "password为 letmein!", "my password is hunter22", "the api key is Tp886612", "password: sunshine", "api_key=sunshine",
    "密码是abc123", "密码是 abc123", "密码是小明123456", "密码是苹果@home", "密码是苹果_家", "密码是大苹果树€", "密码为ａｂｃ１２３", "验证码是6位数字", "密码：苹果树下", "密码是abc?1"])
def test_a_value_a_person_says_is_still_a_credential(words):
    assert content_policy.contains_credential(words) and "[secret removed]" in content_policy.without_credentials(words)


@pytest.mark.parametrize("words", [
    "密码是：sunshine", "密码是:sunshine", "密码为：芝麻开门", "密钥是=sunshine", "my password is:sunshine", "my password is:芝麻开门", "the api key is=sunshine",
    "my password is Müller99", "my password is пароль99", "my password is 小明123456", "my password is correct-horse-battery-staple",
    "my password is blue+green", "my password is open/sesame", "my password is what?ever", "my password is Sonne€",
    "my password is \"blue+green\"", "the api key is " + "abcdefgh" * 3, "ｍｙ password is Müller99", "Password is Müller99?"])
def test_what_follows_is_and_looks_real_is_held(words):
    assert content_policy.contains_credential(words) and "[secret removed]" in content_policy.without_credentials(words)
    assert not content_policy.contains_credential(content_policy.without_credentials(words))


@pytest.mark.parametrize("value", ["Müller99", "blue+green", "Sonne€", "abc123", "what?ever", "correct-horse-battery-staple"])
@pytest.mark.parametrize("label", ["password", "api key", "access token"])
def test_what_a_tool_call_refuses_after_is_a_message_holds_too(label, value):
    words = f"my {label} is {value}"
    assert content_policy.contains_secret(words) and content_policy.contains_credential(words)


@pytest.mark.parametrize("words, held", [
    ("密码是必填的，长度至少8位", False), ("密钥是不是过期了？昨天10点还能用", False), ("Cookie是跨域的吗？端口是3000和8000", False), ("密码是什么；第2个呢", False),
    ("密码是abc?123", True), ("密码是P@ss,word1", True), ("密码是abc,123", True), ("密码是hunter22，帮我登录", True), ("密码是小明123456。", True), ("密码是第2个吗？", True)])
def test_a_mark_ends_the_run_only_behind_a_chinese_character(words, held):
    assert content_policy.contains_credential(words) is held


#: A setting whose name only begins with a label, looked up with its default.
LOOKUPS = ['EXPIRE = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))', 'URL = os.environ.get("ACCESS_TOKEN_URL", "https://x.example/oauth2/token")',
           'TIMEOUT = int(os.environ.get("PASSWORD_RESET_TIMEOUT", "3600"))', 'PATH = os.getenv("DB_PASSWORD_FILE", "/run/secrets/db1")',
           'HEADER = os.getenv("API_KEY_HEADER", "X-Api-Key-2")', 'TTL = os.getenv("REFRESH_TOKEN_TTL", "86400")']


@pytest.mark.parametrize("line", LOOKUPS)
def test_a_setting_looked_up_by_a_longer_name_is_written(line):
    assert not content_policy.contains_secret(line) and content_policy.secret_kind({"content": f"import os\n{line}\n"}) is None


@pytest.mark.parametrize("line", ['x = getenv("DB_PASSWORD", "Tp886612")', "x = os.environ.get('MY_API_KEY', 'Tp886612')",
                                  'password = getenv("DB_PASSWORD_PROD", "Tp886612")'])
def test_a_default_of_the_label_itself_is_held(line):
    assert content_policy.contains_secret(line)


def test_what_a_message_does_not_tell_apart_on_purpose():
    for words in ("密码是base64编码的吗", "access token 是 OAuth2 的吗", "密码：在哪里改？", "password is synthetic-private-value"):      # held back
        assert content_policy.contains_credential(words), words
    for words in ("my password is sunshine", "密码是什么？我有3个账号"):      # not
        assert not content_policy.contains_credential(words), words


#: Longer names that only begin with a label, and what stands in them: a pattern, an address, a path, a name.
@pytest.mark.parametrize("line", [
    'const passwordRegex = "^(?=.*[A-Z])(?=.*[0-9]).{8,}$";', 'access_token_url="https://example.test/login/oauth/access_token",',
    'PASSWORD_PATTERN = "^(?=.*[0-9])(?=.*[a-z]).{8,20}$"', 'PASSWORD_RESET_URL = "/reset-password/"', 'password_file = "/run/secrets/db_password"',
    'PASSWORD_HASHER = "argon2id"', 'password_env = "DB_PASSWORD_2"', 'session_cookie_name = "session_id_v2"', 'passwordInput.className = "mt-2"',
    'passwordInput.setAttribute("aria-describedby", "password-help-1")', 'api_key_url = "https://example.test/v1/keys"'])
def test_a_longer_name_is_another_name(line):
    assert content_policy.secret_kind({"content": line}) is None


def test_memory_and_masks_keep_the_rule_they_had():
    """They hold a person's words, not files of code: only the Chinese word after an English name and a symbol outside ASCII are new."""
    for line in ("password: String(255)", "password: Text(2024)", "password: Moon(sun=rise,", "password: test-password-12", "password: {Password}"):
        assert content_policy.contains_credential(line), line
        assert content_policy.masked(line).startswith("password: [removed]"), line
        assert content_policy.without_credentials(line) != line, line
    for line, value in (("my password是hunter22", "hunter22"), ("password为 Tp886612", "Tp886612"), ("password: sunshine\u20ac", "sunshine\u20ac")):
        assert content_policy.contains_credential(line) and content_policy.contains_secret(line), line
        assert value not in content_policy.masked(line), line
    for line in ("api_key: \u25cf\u25cf\u25cf\u25cf", "密码为 \u2705已设置"):          # a mask, and a mark before a word
        assert not content_policy.contains_secret(line) and content_policy.masked(line) == line, line
    assert content_policy.masked("password: Summer(2024).") == "password: [removed]."       # only what closes the sentence stays


#: Starts a pattern could try again and again, repeated to 1 MB, and as many labels as fit.
_HOSTILE = ["password: ", "password:f(", "password: {", "password= x ", "password: f(a, b=1) ", "password: a.b.", "password: String(8)",
            "password: ::a", "password: " + "(a,b=1" * 60 + " ", "password: getenv(x" + "y" * 70 + ",", 'getenv("x_password', "password:" + "\n" * 300,
            "password: " + "test-" * 58 + "\n", "password", "密码：天 ", "a", " ", "1", "passwordis", "api_key为", "密码是", "model/", "密码是" + "天" * 79, "密码是天?", "密码是：", "my password is ", "password is a+b ", "cookie是a!天",
            "cookie是" + "a" * 199]


@pytest.mark.parametrize("text", [(start * (1_000_000 // len(start) + 1))[:1_000_000] for start in _HOSTILE]
                         + ["password: " + piece * (1_000_000 // len(piece)) for piece in ("f(", "a.", "test-", "min(8)", "=1", ".", ")", "=")]
                         + ["password: " + word * (1_000_000 // len(word)) + "9" for word in ("token", "secret", "password", "api_key")]
                         + ["".join(f"password: f{n}(a,b=1).min(8) = getenv(x, " for n in range(24_000))],
                         ids=lambda text: ascii(text[:16]))
def test_one_megabyte_made_to_be_slow(text):
    for screen in (content_policy.contains_secret, content_policy.contains_credential, content_policy.masked,
                   content_policy.without_credentials, content_policy.ends_in_label):
        began = time.process_time()
        screen(text)
        assert time.process_time() - began < 3, screen.__name__     # about half a second at most on a Mac


def test_the_same_value_is_judged_once(monkeypatch):
    judged, judge = [], content_policy._secret_value
    monkeypatch.setattr(content_policy, "_secret_value", lambda value: judged.append(value) or judge(value))
    assert not content_policy.contains_secret("password: hello-there\n" * 2000)
    assert judged == ["hello-there"]


@pytest.mark.parametrize("text, secret", [
    ("密码：password: hunter2abc", "hunter2abc"),
    ("令牌：access_token: Zx9kLm2Qw", "Zx9kLm2Qw"),
    ("密码：Password is hunter2abc", "hunter2abc"),
])
def test_without_credentials_removes_secret_behind_chained_chinese_and_english_labels(text, secret):
    cleaned = content_policy.without_credentials(text)
    assert secret not in cleaned
    assert not content_policy.contains_credential(cleaned)
