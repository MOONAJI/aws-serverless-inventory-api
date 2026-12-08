# Deployment dan cleanup (AWS Academy Lab Project, us-east-1)

Dokumen ini mencatat langkah yang benar-benar dijalankan dari laptop (WSL Ubuntu, AWS CLI v2, Docker) untuk deployment
as-built: **ECR → ECS Fargate → Application Load Balancer**, dengan data di **S3**.

Lingkungan lab bersifat *long-lived*: resource tetap ada setelah sesi berakhir, tetapi budget terbatas dan tidak bisa
di-reset. Karena itu semua resource dihapus di akhir (bagian [Cleanup](#cleanup)).

## 0. Persiapan setiap sesi

1. Start Lab, lalu salin kredensial dari **AWS Details → AWS CLI: Show** ke `~/.aws/credentials`.
   Kredensial ini rahasia dan berganti setiap sesi; tidak pernah di-commit atau di-screenshot.
2. Atur region dan variabel (nilai disimpan di `~/inventory-vars.txt`, di luar repositori):

```bash
aws configure set region us-east-1
aws configure set cli_pager ""
export AWS_REGION=us-east-1
export ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export BUCKET=inventory-items-$ACCOUNT_ID
export ECR_URI=$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/inventory-api
export VPC=vpc-07f20037706702f2e            # LabVPC
export SUBNET_A=subnet-0b95f18f3a90dd7ff    # Public Subnet 1, us-east-1a
export SUBNET_B=subnet-0b8fb2c93f8916911    # Public Subnet 2, us-east-1b
```

## 1. Pengecekan layanan

| Perintah | Hasil |
| --- | --- |
| `aws dynamodb create-table ...` | `AccessDeniedException` (`dynamodb:CreateTable`) |
| `aws apigatewayv2 create-api ...` | `AccessDeniedException` (`apigateway:POST`) |
| `aws iam create-role ...` (role untuk Lambda) | `AccessDenied` (`iam:CreateRole`); LabRole tidak ada |
| `aws ecr create-repository ...` | Berhasil |
| `aws s3 mb ...` | Berhasil |
| `aws ecs create-cluster ...` | Berhasil |
| `aws iam get-role --role-name PipelineRole` | Dipercaya `ecs-tasks.amazonaws.com`; punya `AmazonS3FullAccess`, `AmazonEC2ContainerRegistryReadOnly`, `CloudWatchLogsFullAccess` |

Kesimpulan: API Gateway diganti ALB, Lambda diganti ECS Fargate, DynamoDB diganti S3. ECR tetap dipakai.

## 2. Bucket S3

```bash
aws s3api create-bucket --bucket $BUCKET
aws s3api get-public-access-block --bucket $BUCKET          # keempat nilai true (bawaan AWS)
aws s3api get-bucket-encryption --bucket $BUCKET            # SSE-S3 (AES256)
```

`put-public-access-block` dan `put-bucket-versioning` ditolak lab; Block Public Access dan enkripsi sudah aktif bawaan.

## 3. Image Docker ke ECR

```bash
sudo service docker start
aws ecr create-repository --repository-name inventory-api --image-scanning-configuration scanOnPush=true
sudo docker build --platform linux/amd64 --provenance=false -t inventory-api:ecs .
aws ecr get-login-password | sudo docker login --username AWS --password-stdin $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com
sudo docker tag inventory-api:ecs $ECR_URI:v1
sudo docker push $ECR_URI:v1
```

Catatan WSL: jika daemon Docker gagal dengan error `iptables ... nf_tables`, jalankan
`sudo update-alternatives --set iptables /usr/sbin/iptables-legacy` (dan `ip6tables`), lalu `sudo service docker start`.

## 4. Security group

```bash
export ALB_SG=$(aws ec2 create-security-group --group-name inventory-alb-sg \
  --description "Inventory API load balancer: HTTP from internet" --vpc-id $VPC --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id $ALB_SG --protocol tcp --port 80 --cidr 0.0.0.0/0

export TASK_SG=$(aws ec2 create-security-group --group-name inventory-task-sg \
  --description "Inventory API tasks: port 8080 from the load balancer only" --vpc-id $VPC --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id $TASK_SG --protocol tcp --port 8080 --source-group $ALB_SG
```

## 5. Load balancer

```bash
export ALB_ARN=$(aws elbv2 create-load-balancer --name inventory-alb --type application --scheme internet-facing \
  --subnets $SUBNET_A $SUBNET_B --security-groups $ALB_SG --query 'LoadBalancers[0].LoadBalancerArn' --output text)
export TG_ARN=$(aws elbv2 create-target-group --name inventory-tg --protocol HTTP --port 8080 \
  --vpc-id $VPC --target-type ip --health-check-path /health --health-check-interval-seconds 15 \
  --healthy-threshold-count 2 --unhealthy-threshold-count 2 --query 'TargetGroups[0].TargetGroupArn' --output text)
aws elbv2 create-listener --load-balancer-arn $ALB_ARN --protocol HTTP --port 80 \
  --default-actions Type=forward,TargetGroupArn=$TG_ARN
aws elbv2 modify-target-group-attributes --target-group-arn $TG_ARN \
  --attributes Key=deregistration_delay.timeout_seconds,Value=30
export ALB_DNS=$(aws elbv2 describe-load-balancers --load-balancer-arns $ALB_ARN --query 'LoadBalancers[0].DNSName' --output text)
```

## 6. ECS cluster, task definition, dan service

`deploy/taskdef.json` berisi task Fargate 0,25 vCPU / 512 MB dengan `PipelineRole` sebagai execution role dan task role,
variabel `BUCKET_NAME`, dan log ke `/ecs/inventory-api`. File ini dibuat dengan nilai dari variabel di atas.

```bash
aws ecs create-cluster --cluster-name inventory-cluster
aws ecs register-task-definition --cli-input-json file://deploy/taskdef.json
aws ecs create-service --cluster inventory-cluster --service-name inventory-api \
  --task-definition inventory-api --desired-count 2 --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNET_A,$SUBNET_B],securityGroups=[$TASK_SG],assignPublicIp=ENABLED}" \
  --load-balancers "targetGroupArn=$TG_ARN,containerName=inventory-api,containerPort=8080" \
  --health-check-grace-period-seconds 30
aws ecs wait services-stable --cluster inventory-cluster --services inventory-api
curl http://$ALB_DNS/health        # {"status": "ok"}
```

`assignPublicIp=ENABLED` diperlukan karena lab tidak punya NAT Gateway: task butuh jalan keluar ke ECR dan S3.
Akses masuk ke task tetap hanya dari security group ALB.

## 7. Pengujian

| Uji | Perintah | Output |
| --- | --- | --- |
| Fungsional | `API_URL=http://$ALB_DNS bash scripts/smoke-test.sh` | `evidence/final/01-smoke-test.txt` |
| Persistensi | buat barang → `aws ecs update-service ... --force-new-deployment` → baca lagi | `evidence/final/07-persistence-test.txt` |
| Keamanan | `curl` ke IP publik task :8080, `curl` objek S3 tanpa kredensial, input tidak valid, `git grep` kredensial | `evidence/final/09-security-test.txt` |
| Failure/recovery | `aws ecs stop-task` pada 1 task sambil `curl` setiap detik selama 180 detik | `evidence/final/11-failure-recovery-test.txt`, `11-recovery-requests.log` |

## Cleanup

Jalankan setelah semua bukti dan video selesai:

```bash
bash scripts/cleanup.sh        # ketik DELETE untuk konfirmasi
```

Urutan yang dilakukan skrip, dan alasannya:

1. Service ECS diturunkan ke 0 task lalu dihapus (task harus berhenti sebelum load balancer dan security group bisa dihapus).
2. Task definition `inventory-api` di-deregister dan dihapus, lalu cluster dihapus.
3. Load balancer dihapus dan ditunggu sampai benar-benar hilang, lalu target group dihapus.
4. Security group task dan ALB dihapus (dicoba ulang sampai network interface dilepas AWS).
5. Repository ECR dihapus beserta image-nya (`--force`).
6. Semua objek di bucket dihapus, lalu bucket dihapus.
7. Log group `/ecs/inventory-api` dihapus.
8. Skrip menampilkan daftar sisa resource; semua daftar harus kosong.

Resource bawaan lab tidak dihapus oleh skrip: EC2 `MonolithicAppServer`, RDS `supplierdb`, role `PipelineRole`/`DeployRole`,
dan `LabVPC`. Untuk menghemat budget, EC2 bawaan lab dapat dihentikan dari EC2 Console (Instance state → Stop).
Setelah cleanup, klik **End Lab**.
