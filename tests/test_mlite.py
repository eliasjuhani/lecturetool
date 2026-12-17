"""The browser's MATLAB (mlite): what lecture code and MATLAB Grader-style checks need, run the way MATLAB runs it."""
import numpy as np
import pytest

import mlite
from test_app import app  # noqa: F401  (fixture)


def out(code):
    r = mlite.run(code)
    assert r["ran"], r["out"]
    return r["out"]


def val(code, name="x"):
    it = mlite.Interp()
    it.run(code)
    return it.ws[name]


def arr(code, name="x"):
    return np.asarray(mlite.mat(val(code, name)))


# ---- the language

def test_display_follows_format_short():
    assert out("x = 5") == "x = 5\n"
    assert out("x = pi") == "x = 3.1416\n"
    assert out("x = 1e-6") == "x = 1.0000e-06\n"
    assert out("s = 'abc'") == "s = 'abc'\n"
    assert "1   2   3" in out("y = [1 2 3]")
    assert out("x = 5;") == ""
    assert out("3 + 4") == "ans = 7\n"


def test_matrices_ranges_and_whitespace_in_brackets():
    assert arr("x = [1 -2 3];").tolist() == [[1, -2, 3]]
    assert arr("x = [1 - 2 3];").tolist() == [[-1, 3]]
    assert arr("a = [1 2]; x = [a' a'];").tolist() == [[1, 1], [2, 2]]
    assert arr("x = [1 2\n3 4];").tolist() == [[1, 2], [3, 4]]
    assert arr("x = 0:0.25:1;").tolist() == [[0, 0.25, 0.5, 0.75, 1]]
    assert arr("x = 5:-2:1;").tolist() == [[5, 3, 1]]
    assert arr("x = 1:0;").shape == (1, 0)
    assert arr("x = 2.*[1 2];").tolist() == [[2, 4]]


def test_indexing_is_one_based_column_major_with_end_and_logicals():
    assert arr("A = [1 2; 3 4]; x = A(2, 1);").tolist() == [[3]]
    assert arr("A = [1 2; 3 4]; x = A(3);").tolist() == [[2]]           # column-major
    assert arr("A = [1 2; 3 4]; x = A(:)';").tolist() == [[1, 3, 2, 4]]
    assert arr("v = 10:10:50; x = v(end);").tolist() == [[50]]
    assert arr("v = 10:10:50; x = v(end-1:end);").tolist() == [[40, 50]]
    assert arr("v = [3 -1 4 -2]; x = v(v > 0);").tolist() == [[3, 4]]
    assert arr("A = magic4(); x = A(2, :);".replace("magic4()", "[1 2 3; 4 5 6]")).tolist() == [[4, 5, 6]]
    assert arr("A = [1 2 3; 4 5 6]; x = A(:, end);").tolist() == [[3], [6]]
    assert arr("v = [1 2 3]; v([1 end]) = 0; x = v;").tolist() == [[0, 2, 0]]


def test_assignment_grows_and_deletes():
    assert arr("x = []; x(3) = 7;").tolist() == [[0, 0, 7]]
    assert arr("x = zeros(2); x(3, 3) = 1;").tolist() == [[0, 0, 0], [0, 0, 0], [0, 0, 1]]
    assert arr("x = 1:5; x(2) = [];").tolist() == [[1, 3, 4, 5]]
    assert arr("x = [1 2; 3 4]; x(:, 1) = [];").tolist() == [[2], [4]]
    assert arr("x = []; for k = 1:3, x(end+1) = k^2; end").tolist() == [[1, 4, 9]]
    assert arr("y = [1 2 3]; x = y; x(1) = 9; x = y;").tolist() == [[1, 2, 3]]   # values, not references


def test_operators_and_precedence():
    assert arr("x = -2^2;").tolist() == [[-4]]
    assert arr("x = 2^-1;").tolist() == [[0.5]]
    assert arr("x = 2^3^2;").tolist() == [[64]]                         # left to right in MATLAB
    assert arr("x = [1 2; 3 4] * [1; 1];").tolist() == [[3], [7]]
    assert arr("x = [1 2] .* [3 4];").tolist() == [[3, 8]]
    assert arr("x = [1 2 3] + [10; 20];").tolist() == [[11, 12, 13], [21, 22, 23]]   # implicit expansion
    assert val("x = 3 > 2 && ~false;").dtype == bool
    assert arr("x = sqrt(-4);").tolist() == [[2j]]
    assert arr("x = [1 2 3]';").shape == (3, 1)
    r = mlite.run("x = [1 2 3] * [4 5 6];")
    assert not r["ran"] and "Incorrect dimensions for matrix multiplication" in r["out"] and "line 1" in r["out"]


def test_control_flow():
    assert out("for k = 1:3\n  if mod(k, 2) == 0\n    disp('even')\n  elseif k == 3\n    disp('three')\n  else\n    disp('odd')\n  end\nend") == "odd\neven\nthree\n"
    assert out("k = 0;\nwhile true\n  k = k + 1;\n  if k > 2, break; end\nend\ndisp(k)") == "3\n"
    assert out("s = 'b';\nswitch s\n  case {'a', 'b'}\n    disp('ab')\n  otherwise\n    disp('other')\nend") == "ab\n"
    assert out("try\n  error('my:id', 'Value %d is bad', 3);\ncatch err\n  disp(err.message)\nend") == "Value 3 is bad\n"
    assert out("total = 0;\nfor k = [1 2; 3 4]\n  total = total + k(1);\nend\ndisp(total)") == "3\n"   # columns


def test_functions_in_the_script_with_several_outputs():
    code = """
[s, p] = sumprod([1 2 3 4]);
fprintf('%d %d\\n', s, p);
disp(fact(5))

function [s, p] = sumprod(v)
    s = sum(v);
    p = prod(v);
end

function r = fact(n)
    if n <= 1
        r = 1;
    else
        r = n * fact(n - 1);
    end
end
"""
    assert out(code) == "10 24\n120\n"


def test_anonymous_functions_capture_their_variables():
    assert out("a = 2; f = @(x) a * x; a = 100; disp(f(3))") == "6\n"
    assert out("g = @(x, y) x + y; disp(g(1, 2))") == "3\n"
    assert arr("x = arrayfun(@(k) k^2, 1:4);").tolist() == [[1, 4, 9, 16]]
    assert out("c = cellfun(@length, {'ab', 'cde'}); disp(c)") == "   2   3\n"


def test_command_syntax():
    r = mlite.run("x = 1:3;\nfigure;\nplot(x, x.^2);\nhold on\ngrid on\nclose all\nformat long\ny = pi")
    assert r["ran"] and "3.141592653589793" in r["out"]


def test_strings_and_printing():
    assert out("fprintf('%5.2f|%-4d|%s\\n', 3.14159, 7, 'ok')") == " 3.14|7   |ok\n"
    assert out("fprintf('%d, ', [1 2 3]); fprintf('\\n')") == "1, 2, 3, \n"     # the format repeats
    assert out("fprintf('%d %d\\n', [1 2; 3 4])") == "1 3\n2 4\n"
    assert out("disp(num2str(pi))") == "3.1416\n"
    assert out("disp(num2str(123.456))") == "123.456\n"
    assert out("disp(['N = ' num2str(71)])") == "N = 71\n"
    assert out("disp(sprintf('%.2e', 12345))") == "1.23e+04\n"
    assert out("disp(upper(strtrim('  hi  ')))") == "HI\n"
    assert out("c = strsplit('a,b,,c', ','); disp(numel(c))") == "3\n"
    assert out("disp(strjoin({'x', 'y'}, '-'))") == "x-y\n"
    assert out("disp(strcmp('a', {'a', 'b'}))") == "   1   0\n"
    assert out("disp(regexprep('abc123', '\\d', '#'))") == "abc###\n"
    assert out("disp(mat2str([1 2; 3 4]))") == "[1 2;3 4]\n"
    assert out('s = "text"; disp(s + " more")') == "text more\n"


def test_cells_and_structs():
    assert out("c = {1, 'two'}; disp(c{2})") == "two\n"
    assert out("c = {}; c{3} = 5; disp(numel(c))") == "3\n"
    assert out("s.a.b = 3; disp(s.a.b)") == "3\n"
    assert out("s = struct('n', 1, 'w', 'x'); f = fieldnames(s); disp(f{2})") == "w\n"
    assert out("s.k = 1; key = 'k'; disp(s.(key))") == "1\n"
    assert out("s.v = [1 2 3]; s.v(2) = 9; disp(s.v)") == "   1   9   3\n"
    assert out("c = {[1 2], [3]}; m = cell2mat(c); disp(m)") == "   1   2   3\n"


# ---- numbers

def test_reductions_go_down_the_columns():
    assert arr("x = sum([1 2; 3 4]);").tolist() == [[4, 6]]
    assert arr("x = sum([1 2; 3 4], 2);").tolist() == [[3], [7]]
    assert arr("x = sum([1 2 3]);").tolist() == [[6]]
    assert arr("x = mean([1 2; 3 4]);").tolist() == [[2, 3]]
    assert arr("x = cumsum(1:4);").tolist() == [[1, 3, 6, 10]]
    assert arr("[~, x] = max([3 9 2]);").tolist() == [[2]]
    assert arr("x = max([1 5], [3 2]);").tolist() == [[3, 5]]
    assert arr("[x, i] = sort([3 1 2], 'descend');").tolist() == [[3, 2, 1]]
    assert arr("x = find([0 1 0 1]);").tolist() == [[2, 4]]
    assert arr("x = round(2.5);").tolist() == [[3]]                    # half away from zero, as MATLAB
    assert arr("x = mod(-1, 3);").tolist() == [[2]]
    assert arr("x = std([2 4 4 4 5 5 7 9]);")[0, 0] == pytest.approx(2.13809, abs=1e-5)
    assert arr("x = numel(zeros(3, 4));").tolist() == [[12]]
    assert arr("[r, c] = size(ones(2, 5)); x = [r c];").tolist() == [[2, 5]]
    assert arr("x = length(zeros(3, 7));").tolist() == [[7]]
    assert arr("x = linspace(0, 1, 5);").tolist() == [[0, 0.25, 0.5, 0.75, 1]]
    assert arr("x = isequal([1 2], [1 2]);").tolist() == [[True]]


def test_linear_algebra():
    assert np.allclose(arr("A = [4 -2; 1 1]; x = eig(A);").reshape(-1), [2, 3])
    assert np.allclose(arr("x = inv([2 0; 0 4]);"), [[0.5, 0], [0, 0.25]])
    assert np.allclose(arr("x = det([1 2; 3 4]);"), -2)
    assert np.allclose(arr("p = polyfit(1:5, 2*(1:5) + 1, 1); x = p;"), [[2, 1]])
    assert np.allclose(arr("x = polyval([1 0 -1], 3);"), 8)
    assert np.allclose(arr("x = norm([3 4]);"), 5)


# ---- signal processing, as the courses use it

def test_window_method_filter_design():
    h = arr("x = fir1(70, 0.5);")
    assert h.shape == (1, 71) and h.sum() == pytest.approx(1)
    assert np.allclose(h[0], h[0, ::-1])                               # linear phase: symmetric
    w = arr("x = hamming(5);")
    assert w.shape == (5, 1) and np.allclose(w.reshape(-1), [0.08, 0.54, 1, 0.54, 0.08])
    assert arr("x = hann(3);").reshape(-1).tolist() == [0, 1, 0]


def test_fft_filter_conv_freqz():
    assert np.allclose(arr("x = abs(fft([1 0 0 0]));"), [[1, 1, 1, 1]])
    assert arr("x = fft([1 2 3]');").shape == (3, 1)
    assert np.allclose(arr("x = filter(1, [1 -0.5], [1 0 0 0]);"), [[1, 0.5, 0.25, 0.125]])
    assert np.allclose(arr("x = filter([1 1]/2, 1, [2 4 6]);"), [[1, 3, 5]])
    assert np.allclose(arr("x = conv([1 1], [1 2 1]);"), [[1, 3, 3, 1]])
    H = arr("[H, w] = freqz([1 1]/2, 1, 4); x = abs(H);")
    assert H.shape == (4, 1) and H[0, 0] == pytest.approx(1)
    assert np.allclose(arr("x = sinc([0 1 0.5]);"), [[1, 0, 2 / np.pi]])


def test_a_dsp_lecture_example_runs_end_to_end_with_plots():
    code = """
Fs = 32000;                 % sampling rate
df = (13.5e3 - 12e3) / Fs;  % normalised transition band
N = ceil(3.3 / df);
if mod(N, 2) == 0, N = N + 1; end
fprintf('N = %d\\n', N);
h = fir1(N - 1, 12.75e3 / (Fs/2));
[H, f] = freqz(h, 1, 1024, Fs);
figure;
subplot(2, 1, 1);
plot(f/1000, 20*log10(abs(H)), 'LineWidth', 1.5); grid on;
xlabel('f (kHz)'); ylabel('|H(f)| (dB)'); title('Hamming, N = 71');
subplot(2, 1, 2);
stem(0:N-1, h, 'filled');
legend('h[n]');
"""
    r = mlite.run(code)
    assert r["ran"], r["out"]
    assert r["out"] == "N = 71\n"
    assert len(r["images"]) == 1


def test_checks_run_in_the_workspace_the_code_left():
    code = "df = (13.5 - 12) / 32;\nN = ceil(3.3 / df);\nif mod(N, 2) == 0, N = N + 1; end"
    r = mlite.run(code, ["assert(N == 71, 'N on %d', N)", "assert(mod(N, 2) == 1)", "assert(N == 70, 'N on %d', N)"])
    assert [t["ok"] for t in r["tests"]] == [True, True, False]
    assert r["tests"][2]["msg"] == "N on 71"
    r = mlite.run("N = undefined_thing + 1;", ["assert(N == 71)"])
    assert not r["ran"] and r["tests"] == [{"ok": False, "msg": None}]
    assert "Unrecognized function or variable 'undefined_thing'" in r["out"]


def test_what_is_not_covered_says_so_by_name():
    r = mlite.run("[b, a] = butter(4, 0.3);")
    assert not r["ran"] and r["unsupported"] and "'butter' is not available" in r["out"]
    r = mlite.run("x = input('give a number: ');")
    assert r["unsupported"] and "Put the value in the code" in r["out"]


def test_errors_name_the_line_and_the_function():
    r = mlite.run("x = 1;\ny = f(2);\n\nfunction r = f(v)\n  r = v(5);\nend")
    assert "Error in f (line 5)" in r["out"] and "Index exceeds" in r["out"]
    r = mlite.run("x = [1 2 3;\n")
    assert not r["ran"]


def test_an_endless_loop_is_stopped(monkeypatch):
    monkeypatch.setattr(mlite, "TIME_LIMIT", 0.3)
    r = mlite.run("k = 0;\nwhile true\n  k = k + 1;\nend")
    assert not r["ran"] and "Stopped after" in r["out"]


def test_only_pages_with_matlab_carry_the_interpreter(home):
    import base64, json, zlib
    import notes
    out = home / "lectures"
    page = {"title": "M", "language": "fi", "ui": {}, "id": "r1", "steps": [
        {"kind": "intro", "paragraphs": ["x"]},
        {"kind": "lesson", "title": "a", "blocks": [{"type": "code", "lang": "matlab", "code": "x = 1"}]},
        {"kind": "done"}], "recap": []}
    html = notes.render_page(notes.normalize_page(page, "m"), out, "m").read_text(encoding="utf-8")
    gz = json.loads(html.split("const MLITE_GZ = ", 1)[1].split(";", 1)[0])
    assert zlib.decompress(base64.b64decode(gz)).decode() == (notes.Path(notes.__file__).parent / "mlite.py").read_text(encoding="utf-8")
    page["steps"][1]["blocks"][0]["lang"] = "python"
    html = notes.render_page(notes.normalize_page(page, "p"), out, "p").read_text(encoding="utf-8")
    assert 'const MLITE_GZ = /*__MLITE__*/"";' in html


def test_only_this_apps_pages_can_run_code_on_this_computer(app):
    from fastapi.testclient import TestClient
    c = TestClient(app.app)
    # another website trying to make the browser call us
    r = c.post("/api/run", json={"lang": "matlab", "code": "disp(1)"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    # a site that pointed its own name at this computer (DNS rebinding)
    r = TestClient(app.app, base_url="http://evil.example:8000").post("/api/run", json={"lang": "matlab", "code": "disp(1)"})
    assert r.status_code == 400
