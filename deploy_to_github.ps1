# ==============================================================================
# DNA AI Dashboard & E-Contract GitHub Pages One-Click Deploy Script (Guarded)
# ==============================================================================
param(
    [string]$CommitMessage = "chore(dashboard): update verified dashboard & sync VIP hub"
)

$ErrorActionPreference = "Stop"
$PSScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -Path $PSScriptRoot

Write-Host "🛡️ [0/4] 배포 전 무결성 · 중복 카드 · 라이브 URL 자동 검증 게이트 실행..." -ForegroundColor Yellow
python "$PSScriptRoot\verify_dashboard.py" --live
if ($LASTEXITCODE -ne 0) {
    Write-Host "`n❌ [배포 차단] 무결성 검증 게이트에서 결함이 발견되어 GitHub 푸시를 중단했습니다!" -ForegroundColor Red
    exit 1
}

Write-Host "🚀 [1/4] Git 저장소 확인 및 브랜치 설정..." -ForegroundColor Cyan
if (!(Test-Path ".git")) {
    git init -b main
    git remote add origin https://github.com/ALEXCHOI21/dna-ai-dashboard.git
} else {
    git branch -M main
}

Write-Host "📦 [2/4] 대시보드 · 전자계약 · 검증 스크립트 스테이징..." -ForegroundColor Cyan
git add index.html contract/ README.md robots.txt verify_dashboard.py deploy_to_github.ps1

Write-Host "✍️ [3/4] Git 커밋 생성..." -ForegroundColor Cyan
git commit -m $CommitMessage
if ($LASTEXITCODE -ne 0) {
    Write-Host "`n❌ [커밋 실패] 변경사항이 없거나 pre-commit 훅 검증에 의해 차단되었습니다." -ForegroundColor Red
    exit 1
}

Write-Host "☁️ [4/4] GitHub Pages (main) 원격 저장소 푸시..." -ForegroundColor Cyan
git push -u origin main
if ($LASTEXITCODE -ne 0) {
    Write-Host "`n❌ [푸시 실패] 원격 저장소 푸시 중 오류가 발생했습니다." -ForegroundColor Red
    exit 1
}

Write-Host "`n✅ [배포 완료] https://dnaai.co.kr/dna-ai-dashboard/ 에 무결성 검증 통과 후 반영되었습니다!" -ForegroundColor Green
