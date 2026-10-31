﻿$ErrorActionPreference = 'Stop'
$src = 'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_build_src.pptx'
$dst = 'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_build_out.pptx'
$base = 'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\'
$imgs = @('汇报页1_结论.png', '汇报页2_现象.png', '汇报页3_判据.png', '汇报页4_处置.png')
$sect = @('结论', '现象', '判据', '定位与处置')
$left = 39.6; $top = 79.2; $w = 880.8; $h = 440.4

$app = New-Object -ComObject PowerPoint.Application
$d = $app.Presentations.Open($src, $false, $false, $false)

# 以第 3 页（章节页）为母版，复制出 4 页正文
for ($i = 0; $i -lt 3; $i++) { $d.Slides.Item(3).Duplicate() | Out-Null }

# 删掉封面(1)、目录(2)、致谢(7)：从后往前删，索引不串
$d.Slides.Item(7).Delete()
$d.Slides.Item(2).Delete()
$d.Slides.Item(1).Delete()

for ($i = 0; $i -lt 4; $i++) {
    $s = $d.Slides.Item(1 + $i)
    $s.Shapes.Title.TextFrame.TextRange.Text = ('{0} {1}' -f ($i + 1), $sect[$i])
    $s.Shapes.AddPicture(($base + $imgs[$i]), 0, -1, $left, $top, $w, $h) | Out-Null
}

if (Test-Path $dst) { Remove-Item $dst -Force }
$d.SaveAs($dst, 24)
Write-Output ('SAVED slides=' + $d.Slides.Count)
$d.Close()
$app.Quit()
