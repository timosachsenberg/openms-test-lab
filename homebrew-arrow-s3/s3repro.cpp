// Arrow's S3 filesystem with Homebrew's apache-arrow and aws-sdk-cpp: initialize S3, make an
// (anonymous, not connecting) S3 filesystem, finalize. Prints each step's status.
#include <arrow/filesystem/s3fs.h>
#include <iostream>

int main()
{
  auto status = arrow::fs::EnsureS3Initialized();
  std::cout << "EnsureS3Initialized: " << status.ToString() << std::endl;
  auto s3 = arrow::fs::S3FileSystem::Make(arrow::fs::S3Options::Anonymous());
  std::cout << "S3FileSystem::Make: " << s3.status().ToString() << std::endl;
  status = arrow::fs::EnsureS3Finalized();
  std::cout << "EnsureS3Finalized: " << status.ToString() << std::endl;
  return 0;
}
