# Inventory API di AWS

Proyek individu mata kuliah Komputasi Awan: perancangan, deployment, dan pengujian layanan inventaris di AWS.
Author: `Rian Prasetya Munaji | 24/545573/TK/60702`

![Diagram arsitektur as-built](docs/architecture-asbuilt.png)

*Diagram di atas adalah arsitektur akhir yang benar-benar berjalan (as-built) di AWS Academy Lab Project.
Arsitektur rancangan awal ada di [docs/architecture.png](docs/architecture.png).*

## Apa yang dibangun

Layanan API untuk mencatat stok barang (inventaris), misalnya peralatan laboratorium. Pengguna dapat menambah barang,
melihat datanya, mengubah jumlah stok atau lokasi, dan menghapusnya lewat permintaan HTTP.

Aplikasi dikemas sebagai **container Docker**, disimpan di **Amazon ECR**, dan dijalankan sebagai **dua task ECS Fargate**
di belakang **Application Load Balancer**. Data setiap barang disimpan sebagai objek JSON di **Amazon S3**, sehingga data
tidak hilang walau container diganti atau mati.

## Layanan AWS yang digunakan

| Layanan | Resource | Peran |
| --- | --- | --- |
| Amazon ECR | repository `inventory-api`, image `v1` | Menyimpan image Docker aplikasi |
| Amazon ECS (Fargate) | cluster `inventory-cluster`, service `inventory-api` (2 task) | Menjalankan container tanpa mengelola server; mengganti task yang mati secara otomatis |
| Elastic Load Balancing | ALB `inventory-alb`, target group `inventory-tg`, listener HTTP :80 | Pintu masuk publik; membagi request ke 2 task dan memeriksa kesehatan lewat `GET /health` |
| Amazon S3 | bucket `inventory-items-<account-id>` | Penyimpanan data persisten: `items/<item_id>.json` |
| Amazon VPC | `LabVPC`, Public Subnet 1 (us-east-1a) dan 2 (us-east-1b), 2 security group | Jaringan; task tersebar di dua Availability Zone |
| AWS IAM | role `PipelineRole` (bawaan lab) | Task execution role dan task role: tarik image dari ECR, tulis log, akses S3 |
| Amazon CloudWatch Logs | log group `/ecs/inventory-api` | Log akses dan error aplikasi |

## Rancangan awal dan layanan pengganti

Arsitektur dirancang sebagai serverless (API Gateway, Lambda, DynamoDB). Di AWS Academy Lab Project, layanan yang diizinkan
dibatasi untuk proyek microservices berbasis container, sehingga beberapa layanan diganti. Pola arsitekturnya tetap sama:
**pintu masuk HTTP → komputasi yang menjalankan kode yang sama → penyimpanan terkelola**.

| Peran | Rancangan | As-built | Alasan |
| --- | --- | --- | --- |
| Pintu masuk | API Gateway (HTTP API) | Application Load Balancer | `apigateway:POST` ditolak |
| Komputasi | AWS Lambda | ECS Fargate | Tidak ada LabRole dan `iam:CreateRole` ditolak, jadi tidak ada role untuk Lambda |
| Penyimpanan | DynamoDB | Amazon S3 | `dynamodb:CreateTable` ditolak |
| Registry image | ECR | ECR | Diizinkan, dipakai sesuai rancangan |

Bukti penolakan: `evidence/final/00-access-denied-lab.png`. Tambahan: `s3:PutBucketVersioning` juga ditolak, sehingga
versioning S3 tidak diaktifkan; pemulihan diuji di lapisan container (ECS).

Kode tidak perlu ditulis ulang. `app/server.py` mengubah setiap request HTTP menjadi event berformat sama dengan
API Gateway/Lambda (payload 2.0) lalu memanggil `lambda_handler`. `app/repository.py` mendukung DynamoDB (`TABLE_NAME`)
dan S3 (`BUCKET_NAME`).

## Endpoint API

Base URL: `http://<DNS load balancer>` (contoh saat pengujian: `http://inventory-alb-999869549.us-east-1.elb.amazonaws.com`).

| Operasi | Endpoint | Berhasil | Gagal |
| --- | --- | --- | --- |
| Create | `POST /items` | 201 + data barang | 400 validasi, 413 body > 64 KB |
| Read | `GET /items/{item_id}` | 200 + data barang | 404 |
| Update | `PUT /items/{item_id}` | 200 + data barang | 400, 404 |
| Delete | `DELETE /items/{item_id}` | 200 `{"deleted": id}` | 404 |
| List | `GET /items` | 200 `{items, count}` | – |
| Health | `GET /health` | 200 `{"status": "ok"}` | – |

Contoh:

```bash
curl -X POST "$API_URL/items" -H 'Content-Type: application/json' \
  -d '{"name":"Oscilloscope","category":"Lab equipment","quantity":3,"location":"Lab 2","min_stock":1}'
```

Entitas `item`: `item_id` (UUID, dibuat API), `name` (wajib, maks. 100 karakter), `category`, `quantity` (integer ≥ 0),
`location`, `min_stock` (integer ≥ 0), `updated_at` (ISO 8601 UTC).

## Struktur repositori

```
app/handler.py          Routing, validasi, dan respons (dipakai Lambda maupun container)
app/repository.py       Penyimpanan: S3Repository (as-built) dan DynamoRepository (rancangan)
app/server.py           Server HTTP untuk container ECS, termasuk GET /health
tests/                  Unit test tanpa AWS (44 tes)
Dockerfile              Image container ECS (python:3.12-slim, user non-root)
Dockerfile.lambda       Image Lambda dari rancangan Week 12
requirements.txt        Dependensi runtime (boto3)
deploy/taskdef.json     Task definition ECS Fargate (file konfigurasi deployment)
docs/deployment-plan.md Langkah deployment dan cleanup lengkap
scripts/smoke-test.sh   Uji fungsional semua endpoint
scripts/cleanup.sh      Menghapus semua resource proyek ini dari AWS
evidence/final/         Bukti pengujian tugas akhir
evidence/               Bukti Week 12 (sandbox)
```

## Menjalankan secara lokal

```bash
python3 -m unittest discover -s tests -t .           # 44 tes, tanpa AWS
docker build -t inventory-api:local .
docker run --rm -p 8080:8080 -e BUCKET_NAME=<bucket> -e AWS_REGION=us-east-1 \
  --env-file <file kredensial sementara> inventory-api:local
curl http://localhost:8080/health
```

## Deployment

Langkah lengkap ada di [docs/deployment-plan.md](docs/deployment-plan.md). Ringkasnya:

1. Buat bucket S3 dan repository ECR.
2. `docker build`, lalu `docker push` image ke ECR dengan tag `v1`.
3. Buat dua security group: ALB (port 80 dari internet) dan task (port 8080 hanya dari ALB).
4. Buat ALB, target group (`/health`), dan listener HTTP :80.
5. Buat cluster ECS, daftarkan `deploy/taskdef.json`, lalu buat service dengan 2 task di dua subnet publik.
6. Uji dengan `scripts/smoke-test.sh`.

## Hasil pengujian

| Uji | Cara | Hasil | Bukti |
| --- | --- | --- | --- |
| Fungsional | `smoke-test.sh` lewat ALB | 201, 200, 200, 200, 200, 404, 400 sesuai harapan | `evidence/final/01-smoke-test.txt`, `02-smoke-test.png` |
| Persistensi | Buat barang, ganti semua task (`--force-new-deployment`), baca lagi | Kedua task berganti ID; barang tetap terbaca (200, data identik) | `07-persistence-test.txt`, `08-persistence-test.png` |
| Keamanan | Akses langsung ke task, akses S3 tanpa kredensial, input tidak valid, cek kredensial di repo | Task timeout; S3 403; 400/400/413/404/405; tidak ada kredensial | `09-security-test.txt`, `10-security-test.png` |
| Failure/recovery | Matikan 1 task sambil memanggil API setiap detik selama 180 detik | 180/180 request 200; ECS membuat task pengganti dalam ±12 detik; 2/2 healthy | `11-failure-recovery-test.txt`, `11-recovery-requests.log`, `12-failure-recovery.png` |

## Keamanan

- **Jaringan:** task hanya menerima port 8080 dari security group ALB; akses langsung ke IP task diblokir.
- **Data:** bucket S3 dengan Block Public Access aktif dan enkripsi SSE-S3 (AES256); objek tidak bisa dibaca publik.
- **Identitas:** container memakai `PipelineRole` lewat task role, tanpa access key di kode, image, atau repositori.
- **Aplikasi:** validasi input, batas body 64 KB, pesan error internal tidak dibocorkan, container berjalan sebagai user non-root.
- **Keterbatasan:** listener masih HTTP (belum HTTPS) dan API belum memakai autentikasi. Lab tidak menyediakan domain
  dan sertifikat ACM; HTTPS dan autentikasi adalah pengembangan berikutnya.

## Trade-offs

- **ECS Fargate vs Lambda:** Fargate selalu menyala (biaya per jam) tetapi tidak ada cold start dan cocok dengan Docker.
  Lambda lebih murah untuk trafik kecil, tetapi tidak bisa dipakai di lab ini.
- **S3 vs DynamoDB:** S3 sangat tahan lama dan murah, tetapi tidak mendukung query; `GET /items` membaca semua objek,
  cukup untuk skala kecil. DynamoDB lebih tepat untuk data besar.
- **2 task di 2 AZ:** biaya dua kali lipat dibanding satu task, tetapi API tetap melayani saat satu task atau satu AZ bermasalah.
- **Subnet publik dengan IP publik:** lab tidak punya NAT Gateway, jadi task butuh IP publik untuk mengakses ECR dan S3;
  akses masuk tetap dibatasi security group.

## Cleanup

Setelah bukti dan video selesai, hapus semua resource proyek ini:

```bash
bash scripts/cleanup.sh
```

Skrip menghapus service dan cluster ECS, task definition, ALB, target group, security group, repository ECR, isi dan bucket S3,
serta log group. Resource bawaan lab (`MonolithicAppServer`, `supplierdb`, `PipelineRole`, `LabVPC`) tidak disentuh.
Detail dan cara memeriksa hasilnya ada di [docs/deployment-plan.md](docs/deployment-plan.md#cleanup).

Seluruh resource (ECS service, task definition, cluster, ALB, target group, security group, dan repository ECR) telah dihapus dengan scripts/cleanup.sh. Bucket S3 inventory-items-153623681794 dan log group /ecs/inventory-api tidak dapat dihapus karena role voclabs di AWS Academy tidak memiliki izin s3:DeleteObject, s3:PutLifecycleConfiguration, logs:DeleteLogGroup, dan logs:PutRetentionPolicy. Keduanya hanya berisi beberapa objek JSON dan log kecil, sehingga biayanya dapat diabaikan.

## Riwayat

Tahap Week 12 (desain dan setup) memakai AWS Academy Cloud Foundations Sandbox dengan Lambda Function URL dan S3.
Buktinya tetap disimpan di `evidence/` sebagai riwayat.
