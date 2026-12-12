#include "stencil.hpp"
#include <fstream>
#include <iostream>
#include <chrono>
#include <stdexcept>
#include <limits>
#include <algorithm>
int main(int argc,char**argv){try{
 if(argc!=9)throw std::runtime_error("usage: reference OP NX NY NZ STEPS INPUT OUTPUT fp32|fp64");
 std::string op=argv[1], mode=argv[8]; if(op!="S7")throw std::runtime_error("operator");
 int nx=std::stoi(argv[2]),ny=std::stoi(argv[3]),nz=std::stoi(argv[4]),steps=std::stoi(argv[5]),r=radius(op); if(nx<=2*r||ny<=2*r||nz<=2*r||steps<0)throw std::runtime_error("dimensions");
 size_t n=size_t(nx)*ny*nz; std::vector<double>a(n),b(n); std::ifstream in(argv[6],std::ios::binary); std::vector<float> buf(std::min(n,size_t(1<<20)));
 for(size_t i=0;i<n;i+=buf.size()){size_t k=std::min(buf.size(),n-i); if(!in.read(reinterpret_cast<char*>(buf.data()),k*4))throw std::runtime_error("short input");for(size_t j=0;j<k;++j)a[i+j]=buf[j];} if(in.peek()!=EOF)throw std::runtime_error("extra input"); b=a;
 auto ts=terms(op); auto start=std::chrono::steady_clock::now();
 for(int t=0;t<steps;++t){
 #pragma omp parallel for collapse(2) schedule(static)
 for(int z=r;z<nz-r;++z)for(int y=r;y<ny-r;++y)for(int x=r;x<nx-r;++x){size_t i=(size_t(z)*ny+y)*nx+x;double v=0;for(auto q:ts)v+=q.w*a[i+int64_t(q.z)*nx*ny+int64_t(q.y)*nx+q.x]; b[i]=mode=="fp32"?double(float(v)):v;} a.swap(b);}
 auto end=std::chrono::steady_clock::now(); std::ofstream out(argv[7],std::ios::binary); if(mode=="fp64")out.write(reinterpret_cast<char*>(a.data()),n*8);else if(mode=="fp32"){for(size_t i=0;i<n;i+=buf.size()){size_t k=std::min(buf.size(),n-i);for(size_t j=0;j<k;++j)buf[j]=float(a[i+j]);out.write(reinterpret_cast<char*>(buf.data()),k*4);}}else throw std::runtime_error("mode"); if(!out)throw std::runtime_error("write");std::cout<<"TIME_MS="<<std::chrono::duration<double,std::milli>(end-start).count()<<"\n";
 }catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}}
